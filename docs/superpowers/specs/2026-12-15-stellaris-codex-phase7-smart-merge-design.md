# Sub-project 7: Field-Level 3-Way Smart Merge — Design Specification

**Date:** 2026-12-15
**Status:** Finalized after external review by GLM
**Parent Project:** Stellaris Codex (`E:\Projects\Stellaris Codex`)
**Roadmap Context:** Phase 7 of the Phases 5–8 roadmap

---

## Goal & Eligibility

Enable **field-level 3-way (Vanilla vs. Left vs. Right) and 2-way Clausewitz smart merging** inside `ManualMergeModal` without duplicating Clausewitz parsing in TypeScript (**Approach A: Backend Clausewitz field merger + tabbed UI**).

### Eligibility
Smart Field Merge applies to **Tier-2 Clausewitz block conflicts** (`tier == "object"`), excluding:
- `rule in {"MERGE", "DUPL", "REPLACE_PATH"}` (already blocked by `ConflictDiffDrawer` and `materializer.py` with HTTP 400),
- `localisation/*` (key/string entries),
- `common/defines` (top-level scalar assignments, not braced blocks),
- `common/scripted_variables` (`@var = value`),
- Malformed or unbalanced blocks where the outer `{ ... }` cannot be cleanly tokenized.

When a conflict is ineligible, `merge-preview` returns `supported: false` with a short `reason`, and `ManualMergeModal` automatically opens the **Raw Clausewitz Editor** fallback.

---

## 1. Tokenizer Offsets & Clausewitz Field Merger

### 1.1 Tokenizer Character Offsets (`stellaris_codex/formats/clausewitz.py`)
Add `start: int = 0` and `end: int = 0` (character offsets into `text`) to `_Token` inside `_tokenize_clausewitz`. `_hash_tokens(...)` and `CACHE_VERSION = 1` remain untouched. This allows `smart_merge.py` to slice statements that share the header or footer line (e.g., `ship_section_template = { prerequisites = ...` or `}next = {`) cleanly without falling back to Raw.

### 1.2 Depth-1 Statement Extraction (`stellaris_codex/patch/smart_merge.py`)
Reuses `_tokenize_clausewitz`, `_find_matching_rbrace`, `_hash_tokens`, and `extract_clausewitz_objects` from `stellaris_codex/formats/clausewitz.py`:
1. Identify the outer block's opening `{` and matching closing `}` via token character offsets:
   - `header`: text through the outer opening `{` (e.g., `building_research_lab_1 = {` or `country_event = {`).
   - `footer`: `}` (trailing closing brace).
2. Scan depth-1 statements (`key OP value`, `key OP { ... }`, or bare values inside list blocks) using exact `(start, end)` character spans so comments and formatting inside a field's raw text are preserved verbatim.
3. Compute each statement's **normalized token hash** via `_hash_tokens(...)` so comment-only or whitespace-only differences between Vanilla, Left, and Right are treated as `agreed`.
4. Group repeated keys (such as `triggered_planet_modifier`, `modifier`, `option`, `inline_script`, `resources`) under a single `MergeField` entry:
   - Store exact raw occurrences and normalized token hashes per occurrence (`[hash_1, hash_2, ...]`).
   - Mark `repeatable = True` when any side has >1 occurrence or when multiple sides define different `{ ... }` block values for the key.
   - Mark `required = True` for mandatory identity keys (`key == "id"` inside `events*` objects) so `Omit` is disallowed.

### 1.3 3-Way vs. 2-Way Classification & Union Rule
- **3-Way Mode (`mode = "3way"`):** Used automatically whenever Vanilla (`layer_index == 0`) participates in `conflict.timeline` and `0 not in {left_layer, right_layer}`:
  - **Both-added union (`auto_both`):** For `repeatable` fields where all Base occurrences remain unchanged in both Left and Right (every Base normalized hash is present in both Left and Right) and each side only added occurrences (not all identical):
    - Classify as `status = "auto_both"`, `default_choice = "both"`, `both_warning = None`.
    - `both_raw` = Base occurrences in Base order, then Right's added occurrences in Right order, then Left's added occurrences whose normalized hash is not already in Base or Right additions.
  - Let `B`, `L`, `R` be the combined normalized token hashes (or `None` if absent):
  - `L == R` → `status = "agreed"`, `default_choice = "left"`.
  - `L == B` and `R != B`:
    - `R is None` → `status = "removed_right"`, `default_choice = "omit"` (the active winner intentionally dropped the field; one-click `Left`/`Base` restores it).
    - `R is not None` → `status = "auto_right"`, `default_choice = "right"`.
  - `R == B` and `L != B`:
    - `L is None` → `status = "removed_left"`, `default_choice = "right"` (keep the active winner's field by default so a stale copy in the losing mod does not silently delete game data; display a prominent `Removed in Left` badge with one-click `Omit`).
    - `L is not None` → `status = "auto_left"`, `default_choice = "left"`.
  - Both differ from Base and each other (or `B is None` and `L != R` without qualifying for `auto_both`) → `status = "conflict"`, `default_choice = "right"`. If `repeatable` and `both_raw` differs from both Left and Right, populate `both_raw` and set `both_warning = "Both sides modified or replaced this block; choosing Both may stack modifiers."`.
- **2-Way Mode (`mode = "2way"`):** Used when Vanilla does not participate or `0 in {left_layer, right_layer}`:
  - `L == R` → `status = "agreed"`, `default_choice = "left"`.
  - Only Left (`R is None`) → `status = "only_left"`, `default_choice = "left"`.
  - Only Right (`L is None`) → `status = "only_right"`, `default_choice = "right"`.
  - Both differ (`L != R`) → `status = "conflict"`, `default_choice = "right"` (with `both_raw` + `both_warning` when `repeatable` and both are `{ ... }` blocks).

### 1.4 Deterministic Block Assembly & Re-Parse Invariant (`assemble_merged_block`)
- **Key ordering:** First-seen key order over `base` fields, then `right` fields, then `left` fields. Repeatable occurrences follow `base` order, then `right` additions, then `left` additions.
- **Formatting:** Each selected field's raw text is cleaned and indented cleanly inside `header` ... `footer`.
- **Output invariant:** `assemble_merged_block(...)` validates (and tests assert) that the assembled text re-parses via `extract_clausewitz_objects` to **1 object** with the same `object_id` (falling back/raising cleanly if invalid).

---

## 2. REST API (`api/routers/conflicts.py`, `api/schemas.py`, `api/routers/patches.py`)

### 2.1 `GET /api/conflicts/{conflict_id}/merge-preview`
Query params: `left_layer: int`, `right_layer: int` (404 if conflict missing, 400 if either layer is absent from `conflict.timeline`).

Response payload (`MergePreviewResponse`):
```python
class MergeFieldDto(BaseModel):
    key: str
    repeatable: bool
    required: bool = False
    status: Literal[
        "agreed", "auto_left", "auto_right", "auto_both",
        "only_left", "only_right", "removed_left", "removed_right", "conflict"
    ]
    default_choice: Literal["left", "right", "both", "base", "omit"]
    base_raw: str | None = None
    left_raw: str | None = None
    right_raw: str | None = None
    both_raw: str | None = None
    both_warning: str | None = None

class MergePreviewResponse(BaseModel):
    conflict_id: str
    supported: bool
    reason: str | None = None
    mode: Literal["3way", "2way"]
    base_layer: int | None = None
    left_layer: int
    right_layer: int
    header: str = ""
    footer: str = ""
    fields: list[MergeFieldDto] = Field(default_factory=list)
    summary: dict[str, int] = Field(default_factory=dict)  # total, agreed, auto_merged, conflicts
    default_merged_text: str = ""
    var_warnings: list[str] = Field(default_factory=list)
```

### 2.2 Dual-Mod `@var` Preservation & Collision Detection
Extend `ResolveConflictRequest` in `stellaris_codex/api/schemas.py` with:
```python
extra_source_layers: list[int] = Field(default_factory=list)
```
In `POST /api/patches/{slug}/resolve-conflict` (`stellaris_codex/api/routers/patches.py`):
- When `extra_source_layers` is empty, behavior is unchanged.
- When `extra_source_layers` is provided (and `custom_content` is present), extract `@var` dependencies referenced in `custom_content` from `extra_source_layers` first, then overlay `@var` definitions from `source_layer` (`source_layer` wins on collision).
- In `merge-preview`, also compare top-level `@var` definitions referenced by `left_text` / `right_text`: if both sides define the same `@var` with different values, populate `var_warnings` so the user is alerted rather than failing silently.

### 2.3 Route Inventory Update
Update `test_api_route_table_order_and_operation_ids` in `tests/test_api.py` to include `("GET", "/api/conflicts/{conflict_id}/merge-preview")` (`49` `/api/*` routes and `49` unique OpenAPI `operationId`s).

---

## 3. Web UI (`web/src/components/ManualMergeModal.tsx`)

Upgrade `ManualMergeModal.tsx` into a tabbed modal:
- **View Tabs:**
  - **Smart Field Merge** (default when `mergePreview?.supported` is `true`).
  - **Raw Clausewitz Editor** (always available; switching from Smart → Raw keeps the live-assembled text; switching back warns/resets cleanly).
- **Smart Field Merge UI:**
  - Header strip showing **3-Way (Base: Vanilla)** or **2-Way** badge, counts (`Conflicts`, `Auto-Merged`, `Agreed`), and a subtle info note when `conflict.timeline` has >2 non-vanilla mods (*"This conflict spans N mods; Smart Merge combines the two selected layers"*).
  - Surface `var_warnings` banner if any `@var` value collides between Left and Right.
  - Filter pills: `Conflicts (N)` / `Changed (N)` / `All (N)`.
  - Bulk actions: **Auto-Merge Defaults**, **Pick All Left**, **Pick All Right**.
  - Per-field card showing field key, status badge (`Conflict`, `Auto-Both`, `Auto-Left`, `Auto-Right`, `Only Left`, `Only Right`, `Removed in Left`, `Removed in Right`, `Agreed`), choice buttons (`Left`, `Right`, `Both` with stacking warning badge when `both_warning` is set, `Base`, `Omit` disabled when `required`), and compact Left/Right/Base previews.
  - On **Save Merged Block to Patch**, passes `source_layer: activeSourceLayer`, `extra_source_layers: [otherLayer]`, and `custom_content: assembledText`.

---

## 4. Verification Criteria

- `tests/test_smart_merge.py`: covers `_Token` character offsets (including shared header/footer lines), 3-way auto-merge (`auto_left`, `auto_right`, `auto_both` union rule, `removed_left -> right` vs `removed_right -> omit`, `agreed`, `conflict` with `both_warning`), 2-way merge, `required` (`id` in `events`), comment/whitespace normalization, `assemble_merged_block` key order & re-parse invariant, and `supported=False` fallback for `MERGE`/`DUPL`/`REPLACE_PATH`/`common/defines`/`localisation`/unbalanced braces.
- `tests/test_api.py`: covers `GET /api/conflicts/{conflict_id}/merge-preview` (3-way, 2-way, blocked rules/`common/defines` fallback, `@var` collision warnings, invalid layer `400`), `POST /api/patches/{slug}/resolve-conflict` with `extra_source_layers` merging `@vars` from both mods, and `49`-route / `49`-`operationId` inventory.
- `web/src/__tests__/Views.test.tsx`: Vitest smoke tests for `ManualMergeModal` Smart Field Merge (3-way, `auto_both`, `required` Omit disabled, Raw tab switch, saving with `extra_source_layers`) and `supported=False` raw fallback.
- Full verification: `pytest -v`, `cd web && npm test && npx tsc --noEmit && npm run build`, and `python run.py --check`.
