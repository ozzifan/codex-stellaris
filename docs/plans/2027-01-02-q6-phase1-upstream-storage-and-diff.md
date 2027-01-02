# Q6 Phase 1: Native Upstream Storage, Pin Library API, `needs_deploy` Diff & Upstream Diff Engine

**Date:** 2027-01-02  
**Spec:** `docs/specs/2027-01-02-patch-source-pinning-and-upstream-diff-design.md` (§3.1, §3.2, §3.3, §3.4 library/helper parts)  
**Scope:** Pure-Python backend modules & unit tests (no FastAPI routes, no external sidecar yet, no frontend).

---

## Goal

Implement the core native-patch upstream baseline and diff foundation:
1. Add backward-compatible provenance fields to `PatchEntry` (and parse them in `_entry_from_dict`).
2. Store text upstream baselines under `codex_patches/<slug>/upstream/<entry_id>.txt` (2 MB cap, BOM-stripped & `\n`-normalized, never deployed, removed on entry delete & rollback-safe).
3. Keep `last_deployed_sha` as `get_patch_latest_sha(slug)` and compute `needs_deploy` via `git diff --quiet <last_deployed_sha> HEAD -- <slug>/mod_tree <slug>/patch.json` (short-circuiting when `latest_sha == last_deployed_sha`), and update `error_log.py:908` to check `needs_deploy`.
4. Implement pin preservation on `upsert_entry`/`upsert_entries_batch`, `clear_source_pin`, `read_upstream_text`, and atomic `pin_entry_sources()` with `SourcePinInput` (never changing `source_mod` or `source_relpath`, never touching `patch.json`/`mod_tree/`, committing pre-existing dirt first).
5. Add `extract_object_hash_and_slice()` in `source_tracking.py`, `build_patch_entry_with_upstream()` in `entry_builder.py` (reading from `tracked` layer + `frozen_refs` from `PlaysetItem.frozen_ref`), shared `current_source_hash()` + `new_in_patch` (after `rule_changed`) + provenance-aware `source_changed` details in `staleness.py`, and `stellaris_codex/patch/upstream_diff.py` (`UpstreamDiffResult`, `compute_upstream_diff`, `suggest_patch_sources`).

---

## Files to Modify / Create

1. **`stellaris_codex/patch/materializer.py`** (modify)
   - Add optional fields to `PatchEntry` (with backward-compatible defaults):
     ```python
     source_pinned_at: str = ""
     source_pin_origin: Literal["", "creation", "manual_live", "caller", "new_in_patch"] = ""
     source_is_binary: bool = False
     source_text_omitted: bool = False
     source_frozen_ref: str = ""
     ```
   - Define `MAX_UPSTREAM_TEXT_BYTES = 2_000_000` in **one** place: `stellaris_codex/patch/source_tracking.py` (imported wherever needed).

2. **`stellaris_codex/patch/source_tracking.py`** (modify)
   - Add `MAX_UPSTREAM_TEXT_BYTES = 2_000_000`.
   - Add `normalize_upstream_text(text: str) -> str`: strips leading `\ufeff` and replaces `\r\n` → `\n`.
   - Add `extract_object_hash_and_slice(raw_bytes: bytes, relpath: str, object_id: str, *, start_line: int | None = None) -> tuple[str, str] | None`:
     - Normalizes `relpath` with `_norm_relpath(relpath)` first (since `parse_manifest_file_objects` in `stellaris_codex/index/cache.py:224,237` gates on lowercase prefixes), calls `parse_manifest_file_objects(raw_bytes, norm_rel)` and `split_lines` (`stellaris_codex/index/resolver.py:430`), locates the matching `ObjectDef` (`object_id`, and `start_line` when given), and returns `(normalized_hash, normalize_upstream_text(slice_text))` or `None` if absent.
   - Add frozen dataclass `SourceHashResult(found: bool, new_hash: str, changed: bool, objects: tuple[ObjectDef, ...])` and helper `evaluate_source_hash(tier, key, source_hash, layer, fe, digest_cache=None) -> SourceHashResult` shared by both `staleness.py` and `upstream_diff.py` (object tier: `changed = not any((o.normalized_hash or "") == source_hash for o in objects)`, `new_hash = objects[0].normalized_hash or ""` when found, diff slices `objects[0]`; file tier: `_lazy_file_sha256(layer, fe, digest_cache)`).

3. **`stellaris_codex/patch/workspace.py`** (modify)
   - Add `SourcePinInput` dataclass:
     ```python
     @dataclass(frozen=True)
     class SourcePinInput:
         entry_id: str
         source_registry_id: str = ""
         source_hash: str = ""
         upstream_text: str | None = None
         source_pin_origin: Literal["manual_live", "caller", "new_in_patch"] = "caller"
         source_pinned_at: str = ""
         source_is_binary: bool = False
         source_text_omitted: bool = False
         source_frozen_ref: str = ""
     ```
   - Update `_entry_from_dict()` to parse `source_pinned_at`, `source_pin_origin`, `source_is_binary`, `source_text_omitted`, `source_frozen_ref`.
   - Add `_upstream_path(patch_dir: Path, entry_id: str) -> Path` → `patch_dir / "upstream" / f"{entry_id}.txt"`.
   - Add `_patch_needs_deploy(self, slug: str, last_deployed_sha: str | None, latest_sha: str | None) -> bool`:
     - If `not last_deployed_sha`: return `False` (never-deployed patches keep today's contract at `workspace.py:347-350` so `baseline.py:1029` does not emit `patch_needs_deploy` and `PatchBuilderView.tsx:922` does not show "Unpublished Changes" beside "Not Deployed").
     - If `latest_sha == last_deployed_sha`: return `False`.
     - Memoise results in `self._needs_deploy_cache: dict[tuple[str, str, str], bool]` (keyed by immutable `(slug, last_deployed_sha, latest_sha or "")`) so repeated `list_patches()` calls after pin commits do not re-spawn `git diff`.
     - On cache miss, run `git diff --quiet <last_deployed_sha> HEAD -- <slug>/mod_tree <slug>/patch.json` with `check=False`: return `proc.returncode != 0` (`True` on diff `1` or missing/unknown SHA `128`).
     - Call `_patch_needs_deploy` in both `list_patches()` (`workspace.py:348-350`) and `get_patch()` (`workspace.py:378-380`).
   - Add helper `_merge_existing_source_pin(existing: PatchEntry | None, incoming: PatchEntry, upstream_text: str | None, *, clear_source_pin: bool) -> tuple[bool, bool]` (returns `(write_upstream, delete_upstream)` and mutates `incoming` per spec §3.2):
     - If `clear_source_pin`: clear all `source_*` fields on `incoming`, return `(False, True)`.
     - Else if `existing` has a pin (`source_registry_id` or `source_hash` or `source_pin_origin == "new_in_patch"`):
       - Check if `incoming.source_relpath != existing.source_relpath or incoming.key != existing.key` (ignoring `source_mod` free text!). If changed:
         - Allow only if caller supplied a complete new pin (`incoming.source_registry_id and incoming.source_hash and (upstream_text is not None or incoming.source_is_binary or incoming.source_text_omitted)`) or `incoming.source_pin_origin == "new_in_patch"`; otherwise raise `ValueError`.
       - If incoming `source_registry_id` and `source_hash` are empty and `incoming.source_pin_origin != "new_in_patch"`: preserve all `existing.source_*` fields, return `(False, False)`.
       - If incoming `source_registry_id` or `source_hash` is non-empty and `upstream_text is None` and not `incoming.source_is_binary` and not `incoming.source_text_omitted`: preserve existing pin and baseline, return `(False, False)`.
     - If `incoming.source_pin_origin == "new_in_patch"`: clear `source_registry_id`/`source_hash`/`source_is_binary`/`source_text_omitted`/`source_frozen_ref`, stamp `source_pinned_at` if empty, return `(False, True)`.
     - If `incoming.source_is_binary`: stamp `source_pinned_at` if empty, return `(False, True)`.
     - If `upstream_text is not None`: stamp `source_pinned_at` if empty; if UTF-8 size `<= MAX_UPSTREAM_TEXT_BYTES`, return `(True, False)`; else set `incoming.source_text_omitted = True`, return `(False, True)`.
     - Otherwise return `(False, False)`.
   - Update `upsert_entry(..., upstream_text: str | None = None, clear_source_pin: bool = False)` and `upsert_entries_batch(..., upstream_texts: Mapping[str, str | None] | None = None, clear_source_pins: Collection[str] = ())`:
     - Include `patch_dir / "upstream" / f"{entry.entry_id}.txt"` in `_snapshot_files(...)` rollback list.
     - Apply `_merge_existing_source_pin` and write/delete `upstream/<entry_id>.txt` atomically.
   - Update `delete_entry()` to also unlink `upstream/<entry_id>.txt` if present (and include in snapshot rollback).
   - Add `read_upstream_text(self, slug: str, entry_id: str) -> str | None`: validates `slug` and `entry_id`, decodes `utf-8-sig` (`errors="replace"`), normalizes `\r\n` → `\n`, returns `None` if missing.
   - Add `pin_entry_sources(self, slug: str, pins: Sequence[SourcePinInput], *, commit_message: str | None = None) -> list[PatchEntry]`:
     - Validates `slug`, checks patch exists, validates every `pin.entry_id` exists in `entries/` (all-or-nothing before mutating).
     - Commits any pre-existing dirt under `<slug>/` first via `git status --porcelain -- <slug>/` + recovery commit (`f"chore({slug}): recover pending workspace changes"`).
     - Snapshots all touched `entries/*.json` + `upstream/*.txt` for rollback on error.
     - **Never** touches `patch.json` or `mod_tree/`. **Never** changes `source_mod` or `source_relpath`.
     - Updates each entry's `source_*` fields, always refreshes `source_pinned_at = pin.source_pinned_at or _utc_now_iso()` (never keeping an old date on a re-pin!), writes/deletes `upstream/<entry_id>.txt` (2 MB cap sets `source_text_omitted = True`), commits once (`git add -A -- <slug>/`).

4. **`stellaris_codex/validate/error_log.py`** (modify)
   - Line 908: replace `last_deployed_sha != latest_sha` with `patch.get("needs_deploy")`:
     `if entry_count > 0 and (last_deployed_sha is None or patch.get("needs_deploy")):` (keeping the never-deployed `is None` branch cleanly with no dead fallback).

5. **`stellaris_codex/patch/entry_builder.py`** (modify)
   - Add `build_patch_entry_with_upstream(..., frozen_refs: Mapping[str, str] | None = None) -> tuple[PatchEntry, bytes | None, str | None]`:
     - Reads `upstream_text` from the **`tracked`** layer (`pick_source_provenance(conflict.timeline, source.layer_index)`), NOT `source`, so saved text always matches `source_hash`.
     - Object tier: slice `tracked`'s `start_line..end_line`, BOM-stripped and `\n`-normalized.
     - File tier (text): read `tracked`'s full file, BOM-stripped and `\n`-normalized (omitting if `> MAX_UPSTREAM_TEXT_BYTES` and setting `source_text_omitted = True`).
     - Binary: `upstream_text = None`, `source_is_binary = True`.
     - Sets `source_pin_origin = "creation"`, `source_pinned_at = _utc_now_iso()`, and `source_frozen_ref = (frozen_refs or {}).get(tracked.registry_id, "")` when `tracked is not None`.
   - Keep `build_patch_entry(...)` returning `(entry, blob_bytes)` by delegating to `build_patch_entry_with_upstream(...)`.

6. **`stellaris_codex/patch/staleness.py`** (modify)
   - Add provenance-aware helper `_source_changed_since_phrase(entry: PatchEntry) -> str`:
     - `date_str = entry.source_pinned_at[:10]` if present else `""`
     - `frozen_suffix = " (frozen copy)" if entry.source_frozen_ref else ""`
     - `"manual_live"` → `f"since it was pinned on {date_str}{frozen_suffix}"` (or `"since it was pinned"` if no date)
     - `"caller"` → `f"since it was supplied by caller on {date_str}{frozen_suffix}"` (or `"since it was supplied by caller"` if no date)
     - default / `"creation"` → `f"since this entry was created{frozen_suffix}"`
   - Keep the folder-rule check (`rule_changed`) **first**. Right after it, if `entry.source_pin_origin == "new_in_patch"`, return `None` (instead of `"unknown"`).
   - Use `_source_changed_since_phrase(entry)` in both `source_changed` `detail` strings (`staleness.py:362,380`).
   - Reuse the shared `object`/`file` hash check helper from `source_tracking.py`.

7. **`stellaris_codex/patch/upstream_diff.py`** (create)
   - Pure-Python module (no FastAPI imports).
   - Constants: `DEFAULT_DIFF_MAX_BYTES = 512_000`.
   - Dataclasses: `UpstreamDiffResult`, `SourceSuggestionCandidate`, `EntrySourceSuggestion`, `PatchSourceSuggestions`.
   - `compute_upstream_diff(entry, world_index, *, old_text, fork_upstream_map=None, frozen_refs=None, diff_max_bytes=DEFAULT_DIFF_MAX_BYTES) -> UpstreamDiffResult`:
     - Single canonical shape matching spec §3.3 (`available`, `reason`, `message`, `is_binary`, `changed`, `source_registry_id`, `source_relpath`, `source_frozen_ref`, `current_is_frozen`, `key`, `tier`, `source_pinned_at`, `source_pin_origin`, `old_hash`, `new_hash`, `unified_diff`, `diff_truncated`).
     - Handles `new_in_patch`, `source_not_in_playset`, `source_object_missing`, `digest_unavailable`, `binary`, `text_omitted`, `no_baseline`, `too_large` (either side `> MAX_UPSTREAM_TEXT_BYTES`, skipping `difflib`), `whitespace_or_encoding_only` (`old_hash != new_hash` and normalized `old_text == new_text`), `unchanged`, and clipped unified diffs.
     - Normalizes both `old_text` and current text (`utf-8-sig`, `\r\n` → `\n`).
   - `suggest_patch_sources(entries, world_index, *, frozen_refs=None, patch_link_targets=(), digest_cache=None) -> PatchSourceSuggestions`:
     - Parses trailing `[<digits>]` from `entry.source_mod` → `mod/ugc_<digits>.mod`. If not an active layer in `world_index.layers`, returns `confidence="source_not_active"` with that `registry_id` and **stops**.
     - If active, verifies `source_relpath` (and `entry.key` for objects); if missing, returns `confidence="source_object_missing"` with empty `current_hash`.
     - Otherwise ranks hints: embedded Workshop ID (`"exact_match"`), `patch_link_targets` from `mod_records.json` (`"link_match"`), exact `mod_name` (`"name_match"`), path/object match (`"path_match"`, or **`"ambiguous"`** when >1 non-patch layer matches without a higher tiebreaker), and `"vanilla"` fallback.
     - Returns `new_in_patch` entries in their own group so users can undo/re-pin them.
     - Reads each source file at most once per call to compute `current_hash` and `is_binary`.

8. **`tests/test_upstream_diff.py`** (create)
   - Tests covering every Phase 1 requirement in spec §4:
     - `upstream/<entry_id>.txt` write/read/delete/rollback, `_entry_from_dict()` round-trip.
     - Pin preservation rules (empty-source keeps pin; non-empty without `upstream_text` keeps pin; `source_mod` rename keeps pin; changed `source_relpath`/`key` raises `ValueError` unless `clear_source_pin=True` or complete new pin; `clear_source_pin=True` wins over incoming fields).
     - `pin_entry_sources()` leaves `patch.json`/`mod_tree/` untouched, commits pre-existing dirt first, never changes `source_mod`/`source_relpath`, updates `source_pinned_at` on re-pin, leaves `needs_deploy == False` with no `patch_needs_deploy` or `patch_undeployed` warning.
     - Never-deployed patch has `needs_deploy is False` and still triggers `patch_undeployed` in `error_log.py`.
     - Pin then redeploy sets `last_deployed_sha == latest_sha`; unknown `last_deployed_sha` sets `needs_deploy == True`.
     - `upsert_entries_batch(..., upstream_texts=..., clear_source_pins=...)` caller API and rollback after a failed delete of a baseline.
     - 2 MB cap (`source_text_omitted` & `too_large` diff guard), binary hash-only handling, `deploy_patch()` never deploys `upstream/`.
     - `extract_object_hash_and_slice()` (including mixed-case path normalization) matches `check_entry_staleness()`.
     - `build_patch_entry_with_upstream()` reads from `tracked` layer (not Codex patch `source`), sets `source_pin_origin="creation"` + `source_frozen_ref` from `frozen_refs`.
     - `compute_upstream_diff()` (object & file tier, duplicate `object_id` parity + slicing `objects[0]`, binary, unchanged, file-tier CRLF/BOM `whitespace_or_encoding_only`, CRLF read normalization, `new_in_patch`, `digest_unavailable`, missing baseline, truncation).
     - `check_entry_staleness()` (`new_in_patch` + blocked live rule → `rule_changed`; provenance-aware `source_changed` details).
     - `suggest_patch_sources()` (`[workshop_id]`, `"source_not_active"` stops without fallback, `"source_object_missing"`, `new_in_patch` group, `patch_link_targets`, `"ambiguous"` multi-mod path).

*Note on documentation:* `CHANGELOG.md`, `ARCHITECTURE.md`, and `README.md` updates for Q6 (including `codex_patches/<slug>/upstream/`, `needs_deploy`, and external sidecar) are scheduled together in **Phase 4** (`docs/plans/2027-01-02-q6-phase4-ui-docs.md`).

---

## Verification

- `python -m pytest tests/test_upstream_diff.py tests/test_error_log_diff.py tests/test_validate.py -q`
- `ruff check stellaris_codex tests`
- `python -m pytest -q`
- Commit cleanly on `feat/patch-source-pinning` (do not push).
