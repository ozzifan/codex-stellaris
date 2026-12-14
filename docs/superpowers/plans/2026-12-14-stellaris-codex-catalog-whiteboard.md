# Stellaris Codex (Sub-project 4: Stellaris Encyclopedia / Catalog & Interactive Tech Whiteboard) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a load-order-aware **English Encyclopedia (Catalog)** with on-demand category stat parsing and English tooltip resolution, plus an **Interactive Pop-Out Tech Whiteboard** (`/?view=tech-whiteboard`) that rewires technology tiers and prerequisites directly into Sub-project 2 patch mods via surgical Clausewitz rewriting.

**Architecture:** `resolve_world_index` populates a lightweight `WorldIndex.winning_objects` map (excluding `localisation/*` and `inline_script`, with `collect_winning_objects=False` during What-If), keeping `CACHE_VERSION = 1` untouched. `stellaris_codex/catalog/` provides lazy memory-cached `LocaStore` and `TechGraph` builders (built outside `state._lock` and guarded by `_catalog_epoch`), category mapping (`common/ship_sizes` for `ships`, plus all 10 curated tabs and generic folders), on-demand stat/modifier parsing, and `rewrite_tech_block` for surgical `tier` / `prerequisites` edits saved atomically via `PatchWorkspace.upsert_entries_batch`.

**Tech Stack:** Python 3.11+, `fastapi>=0.115`, `uvicorn>=0.30`, `httpx>=0.27`, `pytest>=8.0`; Node 20+, Vite, React, TypeScript, Tailwind CSS.

**Spec:** `docs/superpowers/specs/2026-12-14-stellaris-codex-catalog-whiteboard-design.md`

## Global Constraints

- Keep `CACHE_VERSION = 1` untouched (zero forced cold cache rebuild).
- Exclude `localisation/*` and `object_id == "inline_script"` from `WorldIndex.winning_objects`, and pass `collect_winning_objects=False` in `simulate_whatif`.
- Build lazy `LocaStore` and `TechGraph` **outside** `state._lock`, guarded by monotonic `_catalog_epoch` (incremented inside `resolve_active()`), matching `_candidates_epoch`.
- Preserve `OR = { ... }` / `NOR = { ... }` complex tech prerequisites (`has_complex_prerequisites == True`): extract inner tech IDs for graph display without leaking `"OR"`/`"NOR"` into `missing_prerequisites`, allow `tier` edits on those techs, and return `HTTP 400` if `prerequisites` rewrite is attempted.
- Exclude `mod/codex_patch_<slug>.mod` from `existing_basenames` when saving via `POST /api/patches/{slug}/tech-layout` or `POST /api/catalog/send-to-patch` (so re-saving never escalates `~` -> `~~`), and reject `MERGE`/`DUPL`/`REPLACE_PATH` object patching with `HTTP 400`.
- Short-circuit `/?view=tech-whiteboard` at the top of `App.tsx` before mounting the main tab shell or 3s Paradox polling.

## Review Focus

1. **`LocaStore` precedence & fallbacks:** `LOCA_ORDINARY` smallest-UTF-8-basename wins, `LOCA_REPLACE` largest-UTF-8-basename wins, `$key|fmt$` stripping, `edict_<id>`, `_delayed`/`_effects`, `_2`/`_3`/`_4` trait fallback, and case-insensitive `mod_<key>` lookup. *(Pinned in Task 2: `test_loca_store_precedence_fmt_and_category_fallbacks`)*
2. **`OR = { ... }` `has_complex_prerequisites` & `@var` tiers:** Inner tech IDs extracted without `"OR"`/`"NOR"` in `missing_prerequisites`, `@var` resolved on both `tier` and `cost`, `HTTP 400` on prereq edit of `has_complex_prerequisites == True`, `tier` edit allowed. *(Pinned in Task 4 & Task 5: `test_tech_graph_var_tiers_and_complex_prerequisites`)*
3. **`winning_objects` exclusions & `rules.py` tech subfolders:** `common/technology/tier` & `category` excluded from `common/technology`, `localisation/*` & `inline_script` excluded from `winning_objects`, `collect_winning_objects=False` in `simulate_whatif`. *(Pinned in Task 1: `test_winning_objects_exclusions_and_tech_subfolders`)*
4. **Real `common/ship_sizes` stat parsing & depth-1 modifiers:** Extract `max_hitpoints`, `class`, `fleet_slot_size`, `max_speed`, `size_multiplier`, `base_buildtime`, `resources`, and depth-1 `modifier`/`ship_modifier` without descending into `weight_modifier.modifier`. *(Pinned in Task 3: `test_parser_ship_sizes_tech_and_depth1_modifiers`)*
5. **Re-editing existing patch without tilde escalation & `upsert_entries_batch`:** Re-saving `tech-layout` reads existing patch entry, excludes `codex_patch_<slug>` from `existing_basenames`, validates edited-reachable cycles only, and writes a single Git commit. *(Pinned in Task 1 & Task 5: `test_tech_layout_reedit_no_tilde_escalation_and_cycle_guard`)*

---

## File Structure

- Backend:
  - `stellaris_codex/index/rules.py` (modify: add `common/technology/tier`, `common/technology/category`)
  - `stellaris_codex/index/resolver.py` (modify: `WinningObject`, `WorldIndex.winning_objects`, `collect_winning_objects`)
  - `stellaris_codex/validate/whatif.py` (modify: pass `collect_winning_objects=False`)
  - `stellaris_codex/patch/workspace.py` (modify: add `upsert_entries_batch`)
  - `stellaris_codex/catalog/__init__.py`
  - `stellaris_codex/catalog/loca.py` (`LocaStore`, `build_loca_store`, `format_loca_text`, `resolve_entity_loca`)
  - `stellaris_codex/catalog/categories.py` (`CURATED_CATEGORIES`, `map_folder_to_category`, `list_catalog_categories`)
  - `stellaris_codex/catalog/parser.py` (`parse_clausewitz_block`, `extract_entity_stats`, `format_modifier`)
  - `stellaris_codex/catalog/tech_tree.py` (`TechNode`, `TechGraph`, `build_tech_graph`, `get_tech_subgraph`, `rewrite_tech_block`, `detect_cycle_from_nodes`)
  - `stellaris_codex/api/app.py` (modify: `_catalog_epoch`, `/api/catalog/*`, `/api/patches/{slug}/tech-layout`)
- Frontend & Docs:
  - `web/src/api/types.ts`, `web/src/api/client.ts`, `web/src/App.tsx` (modify)
  - `web/src/views/CatalogView.tsx`, `web/src/components/EntityInspectorDrawer.tsx`, `web/src/views/TechWhiteboardView.tsx` (create)
  - `stellaris_codex/static/` (rebuilt production bundle)
  - `README.md` (modify: document Sub-project 4 Catalog & Tech Whiteboard)
- Tests:
  - `tests/test_resolver.py`, `tests/test_patch_workspace.py`, `tests/test_api.py` (extend)
  - `tests/test_catalog.py` (create)

---

### Task 1: Winning-Object Map, Tech Subfolders in `rules.py` & `PatchWorkspace.upsert_entries_batch`

**Files:**
- Modify: `stellaris_codex/index/rules.py`, `stellaris_codex/index/resolver.py`, `stellaris_codex/validate/whatif.py`, `stellaris_codex/patch/workspace.py`
- Modify: `tests/test_resolver.py`, `tests/test_patch_workspace.py`

**Interfaces:**
- Produces:
  - `resolver.py`: `WinningObject` dataclass, `WorldIndex.winning_objects: dict[tuple[str, str], WinningObject]`, `resolve_world_index(..., collect_winning_objects: bool = True)`
  - `workspace.py`: `PatchWorkspace.upsert_entries_batch(self, slug: str, entries: list[PatchEntry], commit_message: str | None = None) -> list[PatchEntry]`

- [ ] **Step 1:** Add `test_winning_objects_exclusions_and_tech_subfolders` to `tests/test_resolver.py` and `test_upsert_entries_batch_single_commit` to `tests/test_patch_workspace.py`.
- [ ] **Step 2:** Run `pytest tests/test_resolver.py tests/test_patch_workspace.py -v` -> confirm failure.
- [ ] **Step 3:** Add `common/technology/tier` & `common/technology/category` (`LIOS`) to `rules.py`, implement `WinningObject` + `WorldIndex.winning_objects` (excluding `localisation/*` and `inline_script`) in `resolver.py`, pass `collect_winning_objects=False` in `whatif.py`, and implement `upsert_entries_batch` in `workspace.py`.
- [ ] **Step 4:** Run `pytest tests/test_resolver.py tests/test_patch_workspace.py -v` -> PASS, commit (`feat(catalog): add WinningObject index, tech subfolder rules, and batch patch upsert`).

---

### Task 2: Lazy English Localisation Store (`loca.py`) & Curated Categories (`categories.py`)

**Files:**
- Create: `stellaris_codex/catalog/__init__.py`, `stellaris_codex/catalog/loca.py`, `stellaris_codex/catalog/categories.py`, `tests/test_catalog.py`

**Interfaces:**
- Consumes: `WorldIndex`, `VfsLayerInput`, `read_layer_bytes`
- Produces:
  - `catalog.loca`: `LocaStore` (`raw_map`, `resolve_loc_text(key, max_depth=6)`, `lookup_case_insensitive(key)`, `resolve_entity_loca(category, object_id, custom_desc_key=None)`), `build_loca_store(world_index: WorldIndex) -> LocaStore`
  - `catalog.categories`: `CategoryDef`, `CURATED_CATEGORIES`, `list_catalog_categories(world_index: WorldIndex) -> list[dict]`

- [ ] **Step 1:** Create `tests/test_catalog.py` with `test_loca_store_precedence_fmt_and_category_fallbacks` and `test_curated_categories_ship_sizes_and_generic`.
- [ ] **Step 2:** Run `pytest tests/test_catalog.py -v` -> confirm failure.
- [ ] **Step 3:** Implement `catalog/__init__.py`, `loca.py` (descending UTF-8 basename for ordinary `localisation/english/`, ascending UTF-8 basename for `localisation/replace/`, `$key|fmt$` stripping, `['concept']`/`§...§!`/`£icon£`/`\"` handling, `edict_`/`_delayed`/`_effects`/`_2`/`_3`/`_4`/CI `mod_` fallbacks), and `categories.py` (`ships` -> `common/ship_sizes`, plus all other 9 curated categories + generic `common/*`/`events`/`prescripted_countries`/`missions`/`situation_log` folders).
- [ ] **Step 4:** Run `pytest tests/test_catalog.py -v` -> PASS, commit (`feat(catalog): add LocaStore with FIOS/LIOS precedence and curated categories`).

---

### Task 3: On-Demand Clausewitz Stat Parser (`parser.py`)

**Files:**
- Create: `stellaris_codex/catalog/parser.py`
- Modify: `tests/test_catalog.py`

**Interfaces:**
- Consumes: `LocaStore`, `extract_referenced_local_vars`
- Produces: `parse_clausewitz_block(block_text: str) -> dict[str, Any]`, `extract_entity_stats(category: str, block_text: str, full_file_text: str, global_vars: dict[str, str], loca: LocaStore) -> dict[str, Any]`, `format_modifier(key: str, value: Any, loca: LocaStore) -> dict[str, str]`

- [ ] **Step 1:** Add `test_parser_ship_sizes_tech_and_depth1_modifiers` (plus buildings/civics/traits checks) to `tests/test_catalog.py`.
- [ ] **Step 2:** Run `pytest tests/test_catalog.py -v` -> confirm failure.
- [ ] **Step 3:** Implement `parser.py` with recursive Clausewitz block parsing, `@var` resolution (`local_vars` + `global_vars`), category extractors (using real `common/ship_sizes` fields `max_hitpoints`, `class`, `fleet_slot_size`, `max_speed`, `size_multiplier`, `base_buildtime`, `resources`, `modifier`/`ship_modifier`, and extracting depth-1 `modifier` only so `weight_modifier.modifier` is ignored), and `format_modifier` with CI `mod_<key>` lookup.
- [ ] **Step 4:** Run `pytest tests/test_catalog.py -v` -> PASS, commit (`feat(catalog): add on-demand Clausewitz stat and modifier parser`).

---

### Task 4: Modded Tech Tree Graph & Surgical Rewriter (`tech_tree.py`)

**Files:**
- Create: `stellaris_codex/catalog/tech_tree.py`
- Modify: `tests/test_catalog.py`

**Interfaces:**
- Consumes: `WorldIndex`, `LocaStore`, `parse_clausewitz_block`, `read_layer_lines`, `extract_clausewitz_objects`
- Produces: `TechNode`, `TechGraph`, `build_tech_graph(world_index: WorldIndex, loca: LocaStore) -> TechGraph`, `get_tech_subgraph(graph: TechGraph, tech_id: str, max_depth: int = 4) -> dict`, `rewrite_tech_block(block_text: str, new_tier: int | str | None = None, new_prerequisites: list[str] | None = None) -> str`, `detect_cycle_from_nodes(adj: dict[str, list[str]], start_nodes: set[str]) -> list[str] | None`

- [ ] **Step 1:** Add `test_tech_graph_var_tiers_and_complex_prerequisites` and `test_rewrite_tech_block_surgical_and_cycle_detection` to `tests/test_catalog.py`.
- [ ] **Step 2:** Run `pytest tests/test_catalog.py -v` -> confirm failure.
- [ ] **Step 3:** Implement `tech_tree.py`: `@var` resolution for both `tier` and `cost`, `has_complex_prerequisites` detection on nested `OR`/`NOR` blocks (collecting inner tech IDs while skipping `OR`/`NOR` keywords), reverse `unlocks`, cycle-guarded `get_tech_subgraph`, reachable-only `detect_cycle_from_nodes`, and token-aware depth-1 `rewrite_tech_block`.
- [ ] **Step 4:** Run `pytest tests/test_catalog.py -v` -> PASS, commit (`feat(catalog): add TechGraph builder and surgical tech block rewriter`).

---

### Task 5: FastAPI `/api/catalog/*` & `/api/patches/{slug}/tech-layout` Endpoints

**Files:**
- Modify: `stellaris_codex/api/app.py`, `tests/test_api.py`

**Interfaces:**
- Consumes: `LocaStore`, `build_loca_store`, `list_catalog_categories`, `extract_entity_stats`, `TechGraph`, `build_tech_graph`, `get_tech_subgraph`, `rewrite_tech_block`, `detect_cycle_from_nodes`, `PatchWorkspace.upsert_entries_batch`, `choose_target_filename`
- Produces:
  - `GET /api/catalog/categories`
  - `GET /api/catalog/entries`
  - `GET /api/catalog/entity?category=...&object_id=...`
  - `POST /api/catalog/send-to-patch` (`400` on `MERGE`/`DUPL`/`REPLACE_PATH`, excludes target patch layer from `existing_basenames`)
  - `GET /api/catalog/tech-tree`
  - `GET /api/catalog/tech-tree/{tech_id}`
  - `POST /api/patches/{slug}/tech-layout` (`400` on cycle or `has_complex_prerequisites` prereq edit, `409` on non-ASCII `LIOS`, re-edit seeds from existing patch entry, excludes target patch layer from `existing_basenames`, single commit via `upsert_entries_batch`)

- [ ] **Step 1:** Add `test_catalog_endpoints_and_send_to_patch` and `test_tech_layout_reedit_no_tilde_escalation_and_cycle_guard` to `tests/test_api.py`.
- [ ] **Step 2:** Run `pytest tests/test_api.py -v` -> confirm failure.
- [ ] **Step 3:** Implement `_catalog_epoch` lazy locking (building `LocaStore` / `TechGraph` outside `self._lock` and committing under epoch check) + all 7 endpoints in `stellaris_codex/api/app.py`.
- [ ] **Step 4:** Run `pytest -v` -> PASS, commit (`feat(api): add /api/catalog endpoints and tech-layout patch builder route`).

---

### Task 6: Web UI (`CatalogView`, `EntityInspectorDrawer`, Pop-Out `TechWhiteboardView`), Static Build & `README.md`

**Files:**
- Modify: `web/src/api/types.ts`, `web/src/api/client.ts`, `web/src/App.tsx`
- Create: `web/src/views/CatalogView.tsx`, `web/src/components/EntityInspectorDrawer.tsx`, `web/src/views/TechWhiteboardView.tsx`
- Generate: `stellaris_codex/static/`
- Modify: `README.md`

- [ ] **Step 1:** Update `web/src/api/types.ts` and `web/src/api/client.ts` with Catalog & Tech Whiteboard interfaces and fetch wrappers.
- [ ] **Step 2:** Implement `CatalogView.tsx` (10 curated category pills + Generic Folder selector, paginated search, mod filter, Overridden Only, **Pop Out Whiteboard** button) and `EntityInspectorDrawer.tsx` (formatted English tooltip, structured stats, modifiers, provenance timeline, raw Clausewitz source, **Pop Out in Tech Whiteboard**, **Edit in Patch Builder**).
- [ ] **Step 3:** Implement `TechWhiteboardView.tsx` (dynamic Tier `0..N` + `Untiered` columns, focused subgraph / Area+Mod scope, SVG Bezier arrows for focused/selected/all `<= 80` nodes, drag-and-drop across Tier columns, port-to-port / click-to-connect edge add with cycle check, click-to-remove edge, locked prereqs badge for `OR = { ... }` techs, per-tech & global reset, and **Save Layout to Patch Mod**), and wire `/?view=tech-whiteboard` short-circuit + **Catalog** tab into `App.tsx`.
- [ ] **Step 4:** Update `README.md` with Sub-project 4 documentation (Catalog Encyclopedia & Pop-Out Tech Whiteboard).
- [ ] **Step 5:** Run full verification in worktree:
  1. `cd web && npx tsc --noEmit && npm run build` (delete `web/tsconfig.tsbuildinfo` if created)
  2. `pytest -v`
  3. `python run.py --check` (read-only smoke test)
  4. Commit (`feat(web): add CatalogView, EntityInspectorDrawer, Pop-Out TechWhiteboard, and docs`) and verify `git status --short` is clean.
