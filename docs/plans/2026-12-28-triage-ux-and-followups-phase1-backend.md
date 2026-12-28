# Phase 1: Backend Fixes — Workshop Orphan Pruning, `planet_classes` Identity, & PR #45 Python Cleanups

**Spec:** `docs/specs/2026-12-28-triage-ux-and-followups-design.md`  
**Phase:** 1 of 2  
**Scope:** Python backend changes and Python unit tests only (no `web/` edits or bundle rebuild).

---

## Step 1: Exclude `WorkshopItemDetails` from Workshop orphan pruning guard

**File:** `stellaris_codex/formats/workshop_sync.py:337-342`

In `_load_acf_known_ids`, remove `"WorkshopItemDetails"` from the iterated ACF sections so only `("WorkshopItemsInstalled", "NeedsDownload", "NeedsUpdate")` are included (still guarded by `isinstance(block, dict)`).

Keep `(workshop_dir / wid).exists()`, `_targets_within_workshop(...)`, and mandatory `backup.save(mod_file)` before `mod_file.unlink()` completely unchanged.

**Tests:** `tests/test_workshop_sync.py:329-417`
- Update the test comment and assertions so `ugc_1003.mod` (missing from `workshop_dir`, present only in `WorkshopItemDetails`) **is pruned** alongside `ugc_1001.mod` (`res_valid.pruned == ["mod/ugc_1001.mod", "mod/ugc_1003.mod"]`).
- Confirm `ugc_1004.mod` (`NeedsDownload`), `ugc_1005.mod` (`NeedsUpdate`), `ugc_1002.mod` (`WorkshopItemsInstalled`), and all local/patch/external descriptors remain preserved.
- Leave `test_present_but_invalid_workshop_folder_is_not_pruned` (`:598-615`) unchanged; it must keep passing.
- Add fail-safe directory-listing tests: monkeypatch `Path.iterdir` to raise `OSError` when scanning `mod/` and when scanning `workshop_dir`, asserting `res.pruned == []`, a warning is recorded, and the descriptor remains on disk.

---

## Step 2: Add `common/planet_classes` `random_list` identity & bump `CACHE_VERSION`

**File:** `stellaris_codex/formats/clausewitz.py`
- Add alongside `TEMPLATE_IDENTITY_FIELDS`:
  ```python
  BLOCK_TYPE_IDENTITY_FIELDS: dict[str, dict[str, str]] = {
      "common/planet_classes": {"random_list": "name"},
  }
  ```
- In `extract_clausewitz_objects`:
  - Resolve `block_type_identities: dict[str, str] | None` by prefix match (`norm_rel.startswith(f"{folder}/")`).
  - Inside the top-level `{ ... }` block branch when `template_spec is None`:
    - If `block_type_identities is not None and key in block_type_identities`:
      - Extract `ident = _extract_direct_child_value(tokens, i + 2, rbrace_idx if closed else n, block_type_identities[key], ignore_case=True)`.
      - If `ident`, append `ObjectDef(object_id=ident, kind=key, start_line=tok.line, end_line=end_line, normalized_hash=_hash_tokens(tokens, i, stmt_end))`.
      - Else increment `missing_id_count` and set `first_skipped_line` if `None`.
    - Otherwise fall through to the standard `object_id=key, kind="entry"` branch.

**File:** `stellaris_codex/patch/smart_merge.py`
- Import `BLOCK_TYPE_IDENTITY_FIELDS` alongside `TEMPLATE_IDENTITY_FIELDS` from `stellaris_codex.formats.clausewitz`.
- In `assemble_merged_block`, update the re-parse path check (`elif norm_cat in TEMPLATE_IDENTITY_FIELDS:` → `elif norm_cat in TEMPLATE_IDENTITY_FIELDS or norm_cat in BLOCK_TYPE_IDENTITY_FIELDS:`) so `common/planet_classes` `random_list` blocks are re-parsed under their real folder and identified by `name` rather than collapsing to `random_list`.

**File:** `stellaris_codex/index/cache.py:20`
- Bump `CACHE_VERSION` from `8` to `9`.

**Tests:** New `tests/test_planet_classes_identity.py`:
- Parser test: `random_list` blocks in `common/planet_classes/*.txt` are identified by `name` (`kind="random_list"`), normal blocks (`pc_continental`) keep `object_id="pc_continental", kind="entry"`, and a `random_list` missing `name` reports `1 missing identity`.
- Resolver test: a mod `random_list` with the same `name` as vanilla resolves as an override, while a mod `random_list` with a different `name` does not conflict.
- Smart Merge test: `build_merge_preview` on two same-`name` `random_list` blocks from two mods (`category="common/planet_classes"`, `object_id=<name>`) is `supported`, and a `pc_*` block in `common/planet_classes` still merges cleanly.

---

## Step 3: PR #45 backend cleanups

1. **Single SQLite connection in `find_launcher_playset` (`stellaris_codex/playsets/paradox_sync.py:176-225`):**
   - Extract `_query_sqlite_playsets(con: sqlite3.Connection) -> list[dict[str, Any]]` shared by `list_sqlite_playsets` and `find_launcher_playset`.
   - Call `_query_sqlite_playsets(con)` inside `find_launcher_playset`'s existing `try/finally` connection instead of calling `list_sqlite_playsets(user_dir)`.

2. **Reject duplicate `tech_id` in `TechLayoutRequest.edits` (`stellaris_codex/api/routers/patches.py:425-438`):**
   - Track `seen_tech_ids: set[str] = set()` in the validation loop before building `adj`; if `edit.tech_id in seen_tech_ids`, raise `HTTPException(status_code=400, detail=f"Duplicate tech_id '{edit.tech_id}' in edits.")`.

3. **Normalize CRLF before file-tier duplicate-path check (`stellaris_codex/patch/materializer.py:532-535`):**
   - For `entry.tier == "file"`, compute `normalized = entry.content.replace("\r\n", "\n")` and compare/store `normalized` in `whole_files`.

4. **Forward `write_cache=not state.read_only` to all four call sites:**
   - `stellaris_codex/api/routers/validate.py` (`validate_candidates_scan`, `:125-158`): snapshot `write_cache = not state.read_only` under `state._lock` and pass `write_cache=write_cache` to `build_or_load_layer_manifest`.
   - `stellaris_codex/validate/whatif.py` (`simulate_whatif`, `:99-103, 174-184`): add keyword-only `write_cache: bool = True` and forward to `build_or_load_layer_manifest`.
   - `stellaris_codex/api/routers/validate.py` (`validate_whatif`, `:176-248`): snapshot `write_cache = not state.read_only` once under `state._lock` and pass it to both add-mod `build_or_load_layer_manifest` calls (`:214-219`, `:222-227`) and to `simulate_whatif`.
   - `stellaris_codex/api/routers/playsets.py` (`preview_fix_dependencies`, `:711-736`): snapshot `write_cache = not state.read_only` under `state._lock` and pass it to `simulate_whatif`.

5. **No extra blank line when inserting both `tier` and `prerequisites` into a single-line block (`stellaris_codex/catalog/tech_tree.py:430-465`):**
   - Collect inserted lines (`tier_line`, `prereq_line`) in `top_inserts: list[str]`.
   - After checking both fields, if `top_inserts` is non-empty, append a single edit `(top_insert_pos, top_insert_pos, f"{top_insert_prefix}{''.join(f'{indent}{line}{nl}' for line in top_inserts)}")`.

**Tests:** Add targeted regression tests in the existing test files for each of the 5 cleanups:
- `find_launcher_playset` opens `sqlite3.connect` once (monkeypatch/spy check).
- `POST /api/patches/{slug}/tech-layout` returns HTTP 400 on duplicate `tech_id`.
- `materialize_patch_tree` succeeds with two identical file-tier entries differing only by `\r\n` vs `\n`.
- `validate_candidates_scan` and `validate_whatif` (both add-mod archive and dir manifest calls): include a positive control proving that with `read_only=False` a fresh cache folder creates `cache_filename(registry_id)`, while with `read_only=True` no cache file is created.
- `simulate_whatif(write_cache=False)`: call directly with an add-mod absent from `manifests` and baseline layers, verifying positive control (`write_cache=True` writes the cache file) and negative (`write_cache=False` writes none).
- `preview_fix_dependencies`: spy on `simulate_whatif` to assert `write_cache=False` is forwarded when `state.read_only=True` (and `True` when `False`).
- `rewrite_tech_block` inserting both `tier` and `prerequisites` into a single-line block has no blank line between them.

---

## Step 4: Verification

- Run `ruff check stellaris_codex tests` (must be clean).
- Run `python -m pytest -q` (all tests pass).
- Do not modify `web/` or `stellaris_codex/static/` in Phase 1.
- Commit all Phase 1 changes on `feat/triage-ux-and-followups`.
- **Docs deferred to Phase 2 (same PR):** `README.md` (`:17`, `:68`, `:71`), `SECURITY.md` (`:9`), `ARCHITECTURE.md` (`:16`), and `CHANGELOG.md` (covering `WorkshopItemDetails` pruning change, `planet_classes` `random_list` identity + `CACHE_VERSION = 9` rebuild + conflict-ID/triage-fingerprint note, Triage UX, and PR #45 cleanups) are all updated together in Phase 2 before the PR is opened.
