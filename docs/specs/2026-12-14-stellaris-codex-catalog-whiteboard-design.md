# Stellaris Codex — Sub-project 4: Stellaris Encyclopedia / Catalog & Interactive Tech Whiteboard

**Date:** 2026-12-14
**Status:** Implemented (v0.1)
**License Target:** MIT (open-source public release after testing)
**Credits:** Authored by Gemini; external review by GLM.

## 1. Overview & Scope

**Sub-project 4** completes the four-phase Stellaris Codex roadmap by turning the active playset's resolved `WorldIndex` into a searchable, load-order-aware **English Encyclopedia (Catalog)** paired with an **Interactive Pop-Out Tech Whiteboard** that writes tier and prerequisite edits directly into Sub-project 2 patch mods.

- **Zero cache rebuild penalty:** Keeps `CACHE_VERSION = 1` intact; all existing `.stellariscodex_cache/` manifests work without modification.
- **Lazy, memory-cached sub-indexes:** English localisation (`LocaStore`) and the modded Tech Graph (`TechGraph`) build lazily on first request and invalidate automatically inside `CodexState.resolve_active()`.
- **Pop-out whiteboard → custom patch:** Drag techs across Tier columns or rewire prerequisites/unlocks visually in a dedicated pop-out window (`/?view=tech-whiteboard`), then save those edits via surgical Clausewitz rewriting straight into a `codex_patches/` patch mod.

---

## 2. Winning-Object Map, Localisation & Categories

### 2.1 Winning-Object Map & Rules Alignment (`stellaris_codex/index/resolver.py`, `rules.py`)
- Add `"common/technology/tier"` (`LIOS`) and `"common/technology/category"` (`LIOS`) to `stellaris_codex/index/rules.py` so Stellaris's tier/category definition subfolders never leak into `common/technology`.
- During `resolve_world_index(layers, compat_version, collect_winning_objects: bool = True)`:
  - Every Tier 2 `(group_cat, object_id)` group already selects its winning `ProvenanceEntry` (whether single-layer Vanilla/Mod or multi-layer conflict).
  - When `collect_winning_objects=True` (default; `simulate_whatif` passes `False`), store a lightweight `WinningObject` record in `WorldIndex.winning_objects: dict[tuple[str, str], WinningObject]`, **excluding** `localisation/*` (225k+ keys handled directly by `LocaStore`) and `inline_script` blocks:
    ```python
    @dataclass(frozen=True)
    class WinningObject:
        category: str            # normalized folder prefix (e.g. "common/technology")
        object_id: str
        kind: str
        winner_layer: int
        winner_mod: str
        winner_registry_id: str
        relpath: str
        start_line: int
        end_line: int
        conflict_id: str | None  # set if >1 layer touched this object
        layer_count: int
    ```
- On `CodexState`, guard lazy `LocaStore` and `TechGraph` builds with a monotonic `_catalog_epoch` incremented inside `resolve_active()` (matching `_candidates_epoch`).

### 2.2 Lazy English Localisation Store (`stellaris_codex/catalog/loca.py`)
- Built lazily on first Catalog/Tech-Tree request from `WorldIndex.active_files` (invalidated when `_catalog_epoch` advances):
  1. Read winning `localisation/english/**/*.yml` files sorted by **descending UTF-8 basename** (so the **smallest UTF-8 basename wins**, matching `LOCA_ORDINARY` in `resolver.py`).
  2. Overlay winning `localisation/replace/**/*.yml` English files sorted by **ascending UTF-8 basename** (so the **largest UTF-8 basename wins**, matching `LOCA_REPLACE` in `resolver.py`).
- **`resolve_loc_text(key, max_depth=6) -> tuple[str, str]`** (returns `(raw_text, formatted_text)`):
  - Strips optional format suffixes inside `$key|fmt$` (e.g. `$tech_lasers|Y$` -> looks up `tech_lasers`) before recursively expanding `$other_key$` references using a `visited` set cycle guard and `max_depth` cap.
  - Formats Stellaris `§G...§!` color codes, `['concept']` markers, and escaped `\"` quotes cleanly, converts `£icon£` to `[icon]`, and normalizes `\n` escapes.
- **Category-Aware Name & Description Lookup:**
  - `common/edicts`: checks `edict_<object_id>` / `edict_<object_id>_desc` first, then falls back to `object_id` / `object_id_desc`.
  - `common/traditions`: description checks `_desc`, `_delayed`, `_effects`, and `_effect` suffixes.
  - `common/traits`: falls back to stripping trailing `_2`/`_3`/`_4` leader-trait tier suffixes when exact key is absent.
  - General fallback: `name` via `loc[object_id]` → `loc[f"{object_id}_name"]` → title-cased `object_id`; `description` via `loc[f"{object_id}_desc"]` → `loc[f"{object_id}_effect"]` → `""`.

### 2.3 Curated Categories & Generic Fallback (`stellaris_codex/catalog/categories.py`)

| Category ID | Display Name | Stellaris Folder(s) |
| :--- | :--- | :--- |
| `technology` | Technologies | `common/technology` |
| `traditions` | Traditions | `common/traditions`, `common/tradition_categories` |
| `ascension_perks` | Ascension Perks | `common/ascension_perks` |
| `civics` | Civics & Origins | `common/governments/civics` |
| `traits` | Traits | `common/traits` |
| `buildings` | Buildings | `common/buildings` |
| `districts` | Districts | `common/districts` |
| `edicts_decisions` | Edicts & Decisions | `common/edicts`, `common/decisions` |
| `ships` | Ship Sizes | `common/ship_sizes` *(note: `common/component_templates` uses inner `key = "..."` blocks inside ~3 top-level wrapper keywords and is deferred to a future `CACHE_VERSION = 2` parser so Sub-project 4 keeps zero cold cache rebuild)* |
| `relics_modifiers` | Relics & Modifiers | `common/relics`, `common/static_modifiers` |
| `generic` | All Other Objects | Any other indexed `common/*` or `events` folder |

---

## 3. On-Demand Clausewitz Stat Parser (`stellaris_codex/catalog/parser.py`)

Runs **only when inspecting a single entity** (`GET /api/catalog/entity`) over its winning `start_line..end_line` slice (via `read_layer_lines`):
1. **Local & Global `@var` Resolution:** Collects file-scoped `@var = ...` definitions from the source file (reusing `extract_referenced_local_vars`) plus winning global variables from `common/scripted_variables/`, substituting numeric values cleanly while preserving dynamic expressions as readable strings.
2. **Recursive Block Parser (`parse_clausewitz_block`):** Parses nested `{ ... }` blocks and `key = value` pairs into Python dicts/lists (preserving repeated keys such as multiple `prerequisites` or `modifier` blocks as lists).
3. **Category-Specific Stat Extractors** (plus generic scalar/modifier fallback):
   - **Technologies:** `area` (`physics`/`society`/`engineering`), `tier`, `cost`, `category`, `is_rare`, `is_dangerous`, `levels`, `prerequisites`, `modifiers`.
   - **Buildings & Districts:** `base_buildtime`, `category`, `resources` (`cost`, `upkeep`, `produces`), `modifiers`.
   - **Civics & Origins:** `is_origin` (`yes`/`no`), `modifiers`, custom `description` key.
   - **Traits:** `cost`, `allowed_archetypes`, `opposites`, `modifiers`.
   - **Traditions & Ascension Perks:** `prerequisites`, `modifiers`.
   - **Edicts & Decisions:** `length`, `resources` (`cost`, `upkeep`), `modifiers`.
   - **Ship Sizes:** `hull`, `armor`, `shield`, `size_multiplier`, `max_speed`, `evasion`, `base_buildtime`, `prerequisites`, `modifiers`.
   - **Relics & Static Modifiers:** `resources` (`cost`), `modifiers`.
4. **Modifier Formatting (`format_modifier(key, val, loca)`):** Looks up `mod_<key>` in `LocaStore` (using case-insensitive lookup fallback if exact key is absent, then falling back to readable title-cased key) and formats `_mult` as signed percentages (`+15%`) and `_add` as signed numbers (`+2`).

---

## 4. Modded Tech Tree Graph & Surgical Patch Rewriter (`stellaris_codex/catalog/tech_tree.py`)

### 4.1 Lazy Tech Graph (`build_tech_graph`)
- Built lazily once on first `/api/catalog/tech-tree*` request and cached on `CodexState` (guarded by `_catalog_epoch`).
- Reads each winning `common/technology/*.txt` file once (building a file-level `@var` map per file + global `common/scripted_variables/`), extracting for every winning tech (`TechNode`):
  - `tech_id`, `name`, `description` (from `LocaStore`), `area`, `tier` (raw + resolved integer when `@var` resolves, e.g. `@fallentechtier`, `@repeatableTechTier`, `@guardiantechtier`, supporting real Stellaris tiers `0..10` and `None` for untiered/start techs), `cost` (raw + resolved numeric), `category`, `is_rare`, `is_dangerous`, `levels`, `winner_layer`, `winner_mod`, `relpath`, `prerequisites: list[str]`, `has_complex_prerequisites: bool` (set `True` when `prerequisites = { ... }` contains nested blocks such as `OR = { ... }` or `NOR = { ... }`, e.g. Vanilla `tech_titans` / `tech_juggernaut`), and computed reverse `unlocks: list[str]`.
- **`get_tech_subgraph(tech_id, max_depth=4)`:** Traverses ancestors (`prerequisites`) and descendants (`unlocks`) with a `visited` set cycle guard, returning `{ root, nodes, edges, missing_prerequisites }`.

### 4.2 Surgical Tech Block Rewriter (`rewrite_tech_block`)
Used when saving Tech Whiteboard layout edits into a Codex patch mod:
- **`rewrite_tech_block(block_text: str, new_tier: int | str | None = None, new_prerequisites: list[str] | None = None) -> str`:**
  - Token-aware scan at **brace depth 1** (top level inside `<tech_id> = { ... }`):
    - If `new_tier is not None`: replaces existing `tier = ...` in place, or inserts `\ttier = <new_tier>` cleanly near the top of the block if absent.
    - If `new_prerequisites is not None`: replaces existing `prerequisites = { ... }` in place (emitting `prerequisites = { "tech_a" "tech_b" }` or `prerequisites = {}` when empty), or inserts it cleanly if absent.
  - Preserves all other fields (`cost`, `area`, `weight`, `modifier`, `potential`, `feature_flags`, comments, and formatting) untouched.

### 4.3 Whiteboard Batch Patch Application (`POST /api/patches/{slug}/tech-layout`)
- Request body: `{ "edits": [{ "tech_id": "...", "tier"?: 3, "prerequisites"?: ["..."] }] }`.
- **Complex-Prerequisite Guard & Cycle Validation:**
  - If any edit sets `prerequisites` on a tech with `has_complex_prerequisites == True`, reject with **`HTTP 400`** so `OR = { ... }` / `NOR = { ... }` blocks are never corrupted (`tier` edits on those techs remain allowed!).
  - Apply proposed prerequisite edits onto the graph in memory and check for cycles **reachable from the edited techs** (`HTTP 400` on cycle, so unrelated pre-existing cycles in third-party mods don't block edits).
- **Batch Upsert (`PatchWorkspace.upsert_entries_batch`) & Re-Edit Safety:**
  1. For each edited tech, if `codex_patches/<slug>/entries/<entry_id>.json` (`entry_id = sha256(f"object:common/technology:{tech_id}")[:16]`) already exists, seed `block_text` and `local_vars` from that existing patch entry so re-editing preserves prior changes; otherwise read the winning tech block + file-scoped `local_vars` from `WorldIndex`.
  2. Apply `rewrite_tech_block(...)`.
  3. Collect `existing_basenames` from `WorldIndex` conflicts + `[Path(winning.relpath).name]`, **excluding `mod/codex_patch_<slug>.mod`'s own layer** so re-saving never escalates `~` -> `~~` -> `~~~`, and choose the `LIOS` target filename via `choose_target_filename("LIOS", "common/technology", slug, existing_basenames, source_relpath=winning.relpath)`.
  4. Save all updated `PatchEntry` records via `PatchWorkspace.upsert_entries_batch(slug, entries, commit_message)` in **one** atomic Git commit (`patch(<slug>): apply tech whiteboard layout (N techs)`).

---

## 5. REST API (`stellaris_codex/api/app.py`)

| Method & Path | Purpose |
| :--- | :--- |
| `GET /api/catalog/categories` | Returns the 10 curated categories + all other indexed `common/*`/`events` folders with winning-object counts |
| `GET /api/catalog/entries` | Paginated (`limit`/`offset`) winning objects filtered by `category`, `folder`, `mod`, `search` (matches ID + resolved English name/desc), `overridden_only` |
| `GET /api/catalog/entity?category=...&object_id=...` | Detailed winning entity: resolved English name/desc, parsed stats, formatted modifiers, full layer provenance timeline, raw Clausewitz source, `conflict_id` |
| `POST /api/catalog/send-to-patch` | Seeds a `PatchEntry` in `codex_patches/<slug>` from a winning Catalog object (extracting `local_vars` and computing winning `LIOS`/`FIOS` filename server-side, excluding target patch's own layer) |
| `GET /api/catalog/tech-tree` | Returns winning tech nodes (`area`, `tier`, `cost`, `is_rare`, `is_dangerous`, `winner_mod`, `prerequisites`, `unlocks`) filtered by `area`, `tier`, `mod`, `search` |
| `GET /api/catalog/tech-tree/{tech_id}` | Returns ancestor/descendant subgraph (`max_depth=4`, cycle-guarded) + `missing_prerequisites` |
| `POST /api/patches/{slug}/tech-layout` | Validates cycles, applies surgical `tier` / `prerequisites` edits via `rewrite_tech_block`, materializes `mod_tree/`, and commits to `PatchWorkspace` |

*(Note: `GET /api/catalog/entity` uses query parameters `?category=...&object_id=...` to avoid Starlette `/` path issues on folder names like `common/technology`.)*

---

## 6. Web UI (`web/`)

1. **`CatalogView.tsx` & `EntityInspectorDrawer.tsx`:**
   - Top-level **Catalog** tab in `App.tsx` with the 10 curated category pills + **All Objects (Generic)** folder dropdown, search bar, winning-mod filter, **Overridden Only** toggle, and **Open Tech Whiteboard** / **Pop Out Whiteboard** buttons.
   - Paginated entity list displaying resolved English name, `object_id`, category/sub-type badge, winning mod, and conflict indicator.
   - `EntityInspectorDrawer` shows resolved English name & formatted tooltip, structured stat cards, formatted modifiers, winning mod + full layer provenance timeline, collapsible raw Clausewitz source, **Open in Tech Whiteboard** (for technologies), and **Edit in Patch Builder** (seeds a `PatchEntry` in a chosen patch mod using a server-side helper `POST /api/catalog/send-to-patch` that extracts `local_vars` and winning `LIOS`/`FIOS` filename).

2. **Interactive Pop-Out Tech Whiteboard (`TechWhiteboardView.tsx`):**
   - Rendered full-screen without main tab chrome when `/?view=tech-whiteboard` is opened (via `window.open` pop-out button, optionally passing `&tech=<tech_id>&area=<area>`), with `App.tsx` short-circuiting before mounting the main tab shell or 3s Paradox polling.
   - **Focused Canvas + Dynamic Tier Columns:** Renders dynamic **Tier 0**..**Tier N** columns (covering modded Tiers `6–10+` plus an **Untiered** column), defaulting to a focused scope (either the focused tech's subgraph or the selected Area + optional Mod filter) so 2,600+ techs stay clean and responsive. Renders SVG Bezier prerequisite → unlock arrows for hovered/selected/focused nodes (plus a "Show All Edges" toggle when `<= 80` visible nodes).
   - **Direct Editing:**
     - Drag-and-drop any tech card between numeric Tier columns (marks `Tier X → Y` pending badge).
     - Click a parent tech's **Unlocks** port then a child tech's **Prerequisite** port (or vice versa) to add a dependency link (with instant client-side cycle rejection), or click any SVG arrow / prerequisite chip to remove a link; locks prerequisite edits on `has_complex_prerequisites == True` techs (`OR = { ... }` badge) while still allowing Tier drags.
     - Per-tech **Reset** and global **Reset All** for unsaved whiteboard changes.
   - **Save Layout to Patch Mod:** Select an existing patch mod (or `+ New Patch…`) and click **Save N Changes to Patch**, calling `POST /api/patches/{slug}/tech-layout` and offering a 1-click shortcut back to Patch Builder / Deploy.

---

## 7. Testing & Verification Strategy

- `tests/test_catalog.py`:
  - `WorldIndex.winning_objects`: excludes `localisation/*` and `inline_script`, skips collection when `collect_winning_objects=False`; `common/technology/tier` & `category` do not leak into `common/technology`.
  - `LocaStore`: `LOCA_ORDINARY` smallest-basename precedence, `localisation/replace/` `LIOS` priority, `$key|fmt$` stripping + recursive `$key$` expansion with cycle guard, `§G...§!` & `£icon£` formatting, and category-aware lookups (`edict_<id>`, `_delayed`, `_2` trait fallback, case-insensitive `mod_<key>`).
  - `parser.py`: structured extraction for Technologies (with `@var` cost & tier resolution), Buildings/Districts, Civics/Origins, Traits, Ship Sizes, and modifier formatting.
  - `tech_tree.py`: prerequisite + reverse `unlocks` graph, `@var` tiers (`@fallentechtier`, Tiers `0..10`), `has_complex_prerequisites` (`OR = { ... }`), cycle-guarded `get_tech_subgraph`, `missing_prerequisites`, and surgical `rewrite_tech_block()` preserving comments, `@var`s, and unrelated blocks.
- `tests/test_api.py` (extended): `/api/catalog/categories`, `/api/catalog/entries`, `/api/catalog/entity?category=...&object_id=...`, `/api/catalog/send-to-patch`, `/api/catalog/tech-tree`, `/api/catalog/tech-tree/{tech_id}`, cycle rejection (`400`) and `has_complex_prerequisites` (`400`) on `POST /api/patches/{slug}/tech-layout`, re-editing an existing patch without tilde escalation via `upsert_entries_batch`, and end-to-end whiteboard layout → patch → deploy → verify updated `tier` & `prerequisites` win in `WorldIndex`!
- **Frontend & Docs:** `cd web && npx tsc --noEmit && npm run build` into `stellaris_codex/static/`, `pytest -v`, and `README.md` update.
