# Phase 2: Suggestions/Dismiss API Routes & `reorder_playset_relative` Fix

**Goal:** Expose `GET /api/mod-records/suggestions` and `POST /api/mod-records/suggestions/dismiss` on `mod_records.router`, extend `POST /api/mod-records/links` with optional `source` (`"user" | "steam"`) and `quote`, apply the PR 1 follow-up fix to `reorder_playset_relative` (`undone_by_link` relative-order + full-revert check), update both pinned route-count assertions in `tests/test_api.py` (`70 -> 72`), and add API integration tests.

**Base Commit:** `e0f877e` (`feat: add Steam description suggestion parser and dismiss_suggestion`)

---

## Files to Modify

1. **`stellaris_codex/playsets/steam_suggestions.py`**
   - Guard against malformed non-`Mapping` values inside `steam_items` (skip any entry where `not isinstance(item, Mapping)` so a corrupt entry in `steam_meta.json` never causes `AttributeError` / HTTP 500).

2. **`stellaris_codex/api/schemas.py`**
   - Extend `CreateModLinkRequest`:
     - `source: Literal["user", "steam"] = "user"`
     - `quote: str = ""`
   - Add `DismissSuggestionRequest`:
     - `registry_id: str`
     - `target_registry_id: str`

3. **`stellaris_codex/api/routers/mod_records.py`**
   - Import `MAX_QUOTE_LENGTH` from `stellaris_codex.playsets.mod_records` and `extract_steam_suggestions` from `stellaris_codex.playsets.steam_suggestions`.
   - In **`POST /api/mod-records/links`**:
     - Validate `len(req.quote) <= MAX_QUOTE_LENGTH` (HTTP 400 if exceeded).
     - Pass `source=req.source` and `quote=req.quote` to `state.record_store.add_link(...)` (which clears `target_registry_id` from `dismissed` and normalizes/truncates `quote`).
   - Add **`GET /api/mod-records/suggestions`** (plain sync `def get_mod_suggestions`, mounted after `PUT /api/mod-records/notes` so existing route order is preserved and CPU-bound parsing runs on a worker thread):
     - Load `loaded = state.record_store.load()` (catching `(ModRecordsUnavailableError, ModRecordsSchemaError)` → HTTP 503).
     - Load `raw_items = state.steam_client._load_cache().get("items", {})`; pass `{k: v for k, v in raw_items.items() if isinstance(v, Mapping)}` (or rely on the guard in `steam_suggestions.py`).
     - Call `bundles = extract_steam_suggestions(state.descriptor_map, steam_items, loaded)`.
     - Serialize response:
       ```python
       mods_out = {
           reg_id: {
               "registry_id": reg_id,
               "suggestions": [asdict(s) for s in bundle.suggestions],
               "conflicts": [asdict(c) for c in bundle.conflicts],
               "advice": [asdict(a) for a in bundle.advice],
               "suggestion_count": len(bundle.suggestions),
           }
           for reg_id, bundle in sorted(bundles.items())
       }
       total_suggestions = sum(len(b.suggestions) for b in bundles.values())
       return {
           "mods": mods_out,
           "total_suggestions": total_suggestions,
           "warnings": list(loaded.warnings),
       }
       ```
     - Never modifies `mod_records.json` or any playset.
   - Add **`POST /api/mod-records/suggestions/dismiss`** (plain sync `def dismiss_mod_suggestion`, mounted after `GET /api/mod-records/suggestions`):
     - `.strip()` both `req.registry_id` and `req.target_registry_id`.
     - HTTP 400 if either empty, equal, or `== "vanilla"`.
     - HTTP 404 if either ID is absent from `state.descriptor_map` (matching `POST /api/mod-records/links` so stale/uninstalled IDs cannot pollute `mod_records.json`).
     - Call `loaded = state.record_store.dismiss_suggestion(mod_id, target_id)` with exact error mapping:
       - `PermissionError` → HTTP 403 (`read_only` mode)
       - `(ModRecordsUnavailableError, ModRecordsSchemaError)` → HTTP 503
       - `ValueError` → HTTP 400 (empty/equal/`"vanilla"`/200-cap exceeded)
     - Never modifies any playset.
     - Return `_build_records_payload(state, loaded, steam_items)` (`{"records": ..., "warnings": ...}`).

4. **`stellaris_codex/api/routers/playsets.py`**
   - In `reorder_playset_relative` (around lines 1035–1047), replace strict-adjacency `undone_by_link` check with relative-order comparison **plus** full-revert detection:
     ```python
     orig_enabled_order = [
         i.registry_id
         for i in ps.items
         if i.type == "mod" and i.enabled and i.registry_id
     ]
     requested_enabled_order = [
         i.registry_id
         for i in requested_items
         if i.type == "mod" and i.enabled and i.registry_id
     ]
     sim_enabled_order = [
         i.registry_id
         for i in sim_items
         if i.type == "mod" and i.enabled and i.registry_id
     ]
     moved_pos = sim_enabled_order.index(moved_reg) if moved_reg in sim_enabled_order else -1
     target_pos = sim_enabled_order.index(target_reg) if target_reg in sim_enabled_order else -1
     if req.relation == "before":
         order_violated = moved_pos > target_pos
     else:
         order_violated = moved_pos < target_pos
     reverted_to_original = (
         requested_enabled_order != orig_enabled_order
         and sim_enabled_order == orig_enabled_order
     )
     undone_by_link = order_violated or reverted_to_original
     ```

5. **`tests/test_api.py`**
   - Update `test_api_route_table_order_and_operation_ids`:
     - Append `("GET", "/api/mod-records/suggestions")` and `("POST", "/api/mod-records/suggestions/dismiss")` after `("PUT", "/api/mod-records/notes")`.
     - Update **both** hardcoded counts (`assert len(api_routes) == 72`, comment at line 1125, and `assert len(set(operation_ids)) == 72`).

6. **`tests/test_mod_records_api.py`**
   - Add integration tests for:
     - `GET /api/mod-records/suggestions`:
       - returns `suggestions`, `conflicts`, `advice`, and `suggestion_count` (actionable only);
       - empty cache returns 200 with `mods == {}` and `total_suggestions == 0`;
       - malformed non-object Steam cache entry (`"111": "corrupt"`) does not 500;
       - returns 503 on `ModRecordsUnavailableError` and `ModRecordsSchemaError` (`{"schema_version": 2}`);
       - never modifies any playset.
     - `POST /api/mod-records/links`:
       - omitting `source` and `quote` persists `source == "user"` and `quote == ""`;
       - `source="steam"` and `quote` of **exact 500 chars** succeeds and persists both;
       - `len(quote) > 500` returns HTTP 400;
       - clears `target` from `dismissed` when previously dismissed.
     - `POST /api/mod-records/suggestions/dismiss`:
       - persists target in `dismissed`, suppresses suggestion on subsequent `GET /api/mod-records/suggestions`, returns `{"records": ..., "warnings": ...}` (no inline suggestions);
       - returns 404 for unknown `registry_id` or `target_registry_id`;
       - returns 400 on invalid IDs or 200-cap overflow, 403 in `read_only` mode, 503 on store unavailable/schema error;
       - never modifies any playset.
     - `reorder_playset_relative` follow-up fix:
       - `[M, P, Z, T]` (`P -> M`), requesting `"move M before T"` → `undone_by_link: false`, HTTP 200, applies `[Z, M, P, T]`.
       - Existing regression `[X, T, M, Y]` (`M -> T`), requesting `"move M after X"` → reverted to original → `undone_by_link: true`, HTTP 409.
       - `[M, P, Z, T]` (`P -> M`), requesting `"move M before Z"` → reverted to original → `undone_by_link: true`, HTTP 409.
       - **Direct `order_violated` (`before`):** `[T, A, M, B]` (`M -> T`), requesting `"move M before T"` → enforced `[T, M, A, B]` (`!= orig`, `1 > 0`) → `undone_by_link: true`, HTTP 409, nothing saved.
       - **Direct `order_violated` (`after`):** `[X, A, Q, B]` (`Q -> X`), requesting `"move X after Q"` → enforced `[A, X, Q, B]` (`!= orig`, `1 < 2`) → `undone_by_link: true`, HTTP 409, nothing saved.

---

## Verification

1. Run `pytest tests/test_mod_records_api.py tests/test_api.py tests/test_steam_suggestions.py tests/test_mod_records.py -v`.
2. Run `ruff check stellaris_codex/playsets/steam_suggestions.py stellaris_codex/api/schemas.py stellaris_codex/api/routers/mod_records.py stellaris_codex/api/routers/playsets.py tests/test_api.py tests/test_mod_records_api.py`.
