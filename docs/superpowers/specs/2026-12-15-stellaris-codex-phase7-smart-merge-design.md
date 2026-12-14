# Sub-project 7: Field-Level 3-Way Smart Merge — Design Specification

**Date:** 2026-12-15
**Status:** Draft (awaiting user approval)
**Parent Project:** Stellaris Codex (`E:\Projects\Stellaris Codex`)
**Roadmap Context:** Phase 7 of the Phases 5–8 roadmap

---

## Goal & Eligibility

Enable **field-level 3-way (Vanilla vs. Left vs. Right) and 2-way Clausewitz smart merging** inside `ManualMergeModal` without duplicating Clausewitz parsing in TypeScript (**Approach A: Backend Clausewitz field merger + tabbed UI**).

### Eligibility
Smart Field Merge applies to **Tier-2 Clausewitz block conflicts** (`tier == "object"`), excluding:
- `localisation/*` (key/string entries),
- `common/defines` (top-level scalar assignments, not braced blocks),
- `common/scripted_variables` (`@var = value`),
- Malformed or unbalanced blocks where the outer `{ ... }` cannot be cleanly tokenized.

When a conflict is ineligible (such as Tier-1 `tier == "file"` conflicts, `common/defines`, or malformed text), `merge-preview` returns `supported: false` with a short `reason`, and `ManualMergeModal` automatically opens the **Raw Clausewitz Editor** fallback.

---

## 1. Clausewitz Field Merger (`stellaris_codex/patch/smart_merge.py`)

Reuses `_tokenize_clausewitz`, `_find_matching_rbrace`, and `_hash_tokens` from `stellaris_codex/formats/clausewitz.py`.

### 1.1 Depth-1 Statement Extraction
For each side's raw object block (`base_text`, `left_text`, `right_text`):
1. Identify the outer block's opening `{` and matching closing `}`:
   - `header`: text through the outer opening `{` (e.g., `building_research_lab_1 = {` or `country_event = {`).
   - `footer`: closing `}` (plus trailing newline if present).
2. Scan depth-1 statements (`key OP value` or `key OP { ... }` or bare value inside list blocks) using exact character offsets (via token line/column or direct offset tracking) so comments and formatting inside a field's raw text are preserved verbatim.
3. Compute each statement's **normalized token hash** via `_hash_tokens(...)` so comment-only or whitespace-only differences between Vanilla, Left, and Right are treated as `agreed` rather than false conflicts.
4. Group repeated keys (such as `triggered_planet_modifier`, `modifier`, `option`, `inline_script`, `resources`) under a single `MergeField` entry:
   - Track exact raw occurrences (`[raw_1, raw_2, ...]`) and a combined normalized hash.
   - Mark `repeatable = True` when any side has >1 occurrence or when multiple sides define different values for a block statement (`value` starting with `{`).
   - Compute `both_raw`: Left's occurrences concatenated with Right's occurrences whose normalized token hash is not already present in Left's occurrences.

### 1.2 3-Way vs. 2-Way Classification
- **3-Way Mode (`mode = "3way"`):** Used automatically whenever Vanilla (`layer_index == 0`) participates in `conflict.timeline` and `0 not in {left_layer, right_layer}`.
  - Let `B`, `L`, `R` be the normalized token hashes (or `None` if absent) for Base, Left, Right:
  - `L == R` → `status = "agreed"`, `default_choice = "left"` (`"omit"` if both `None`, though fields only appear if present in at least one side).
  - `L == B` and `R != B` → `status = "auto_right"` (only Right changed or added it), `default_choice = "right"` (or `"removed_right"` -> `default_choice = "omit"` if `R is None`).
  - `R == B` and `L != B` → `status = "auto_left"` (only Left changed or added it), `default_choice = "left"` (or `"removed_left"` -> `default_choice = "omit"` if `L is None`).
  - `B is None` and `L != R` (`L` and `R` both present) → `status = "conflict"`, `default_choice = "right"` (tie-broken to winner/right side, flagged for review).
  - `B is not None`, `L != B`, `R != B`, `L != R` → `status = "conflict"`, `default_choice = "right"`.
- **2-Way Mode (`mode = "2way"`):** Used when Vanilla does not participate or `0 in {left_layer, right_layer}`:
  - `L == R` → `status = "agreed"`, `default_choice = "left"`.
  - Only Left has field (`R is None`) → `status = "only_left"`, `default_choice = "left"`.
  - Only Right has field (`L is None`) → `status = "only_right"`, `default_choice = "right"`.
  - Both differ (`L != R`) → `status = "conflict"`, `default_choice = "right"`.

### 1.3 Deterministic Block Assembly (`assemble_merged_block`)
Fields are ordered deterministically (preserving Base/Right structural order, inserting Left-only fields in relative order) and indented cleanly inside `header` ... `footer` (reusing each field's selected `raw` text, stripped of outer leading/trailing blank lines).

---

## 2. REST API (`api/routers/conflicts.py`, `api/schemas.py`, `api/routers/patches.py`)

### 2.1 `GET /api/conflicts/{conflict_id}/merge-preview`
Query params: `left_layer: int`, `right_layer: int` (both must participate in `conflict.timeline`, else `400`).

Response payload (`MergePreviewResponse`):
```python
class MergeFieldDto(BaseModel):
    key: str
    repeatable: bool
    status: Literal[
        "agreed", "auto_left", "auto_right",
        "only_left", "only_right", "removed_left", "removed_right", "conflict"
    ]
    default_choice: Literal["left", "right", "both", "base", "omit"]
    base_raw: str | None = None
    left_raw: str | None = None
    right_raw: str | None = None
    both_raw: str | None = None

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
```

### 2.2 Dual-Mod `@var` Preservation on Save
Extend `ResolveConflictRequest` in `stellaris_codex/api/schemas.py` with:
```python
extra_source_layers: list[int] = Field(default_factory=list)
```
In `POST /api/patches/{slug}/resolve-conflict` (`stellaris_codex/api/routers/patches.py`):
- Keep existing `source_layer` validation and behavior unchanged when `extra_source_layers` is empty.
- When `extra_source_layers` is provided (and `custom_content` is present), extract `@var` dependencies referenced in `custom_content` from `extra_source_layers` first, then overlay `@var` definitions from `source_layer` (so the chosen primary `source_layer` wins on any `@var` name collision).

### 2.3 Route Inventory Update
Update `test_api_route_table_order_and_operation_ids` in `tests/test_api.py` to include `("GET", "/api/conflicts/{conflict_id}/merge-preview")` (`49` `/api/*` routes and `49` unique OpenAPI `operationId`s).

---

## 3. Web UI (`web/src/components/ManualMergeModal.tsx`)

Upgrade `ManualMergeModal.tsx` into a tabbed modal without breaking existing raw-editor workflows:
- **View Tabs:**
  - **Smart Field Merge** (default when `mergePreview?.supported` is `true`).
  - **Raw Clausewitz Editor** (always available; shows live-assembled text from Smart Field Merge when switching from Smart → Raw, and shows a small reset/warning note if switching back from modified Raw → Smart).
- **Smart Field Merge UI:**
  - Header strip showing **3-Way (Base: Vanilla)** or **2-Way** mode badge + counts (`Conflicts`, `Auto-Merged`, `Agreed`).
  - Filter pills: `Conflicts (N)` / `Changed (N)` / `All (N)` (defaulting to `Changed` when conflicts exist or `All` when small).
  - Bulk actions: **Auto-Merge Defaults**, **Pick All Left**, **Pick All Right**.
  - Per-field card showing the field key, status badge (`Conflict`, `Auto-Left`, `Auto-Right`, `Only Left`, `Only Right`, `Removed`, `Agreed`), and choice buttons (`Left`, `Right`, `Both` when `both_raw` is available, `Base` when `base_raw` is available, `Omit`), plus compact read-only previews of Left / Right / Base snippets.
  - On **Save Merged Block to Patch**, passes `source_layer: activeSourceLayer`, `extra_source_layers: [otherLayer]`, and `custom_content: assembledText`.

---

## 4. Verification Criteria

- `tests/test_smart_merge.py`: covers 3-way auto-merge (`auto_left`, `auto_right`, `removed_left`, `removed_right`, `agreed`, `conflict`), 2-way merge (`only_left`, `only_right`, `conflict`, `agreed`), repeatable blocks & `both_raw` deduplication, comment/whitespace normalization, `assemble_merged_block`, and `supported=False` fallback for `common/defines` / `localisation` / unbalanced braces.
- `tests/test_api.py`: covers `GET /api/conflicts/{conflict_id}/merge-preview` (3-way, 2-way, `common/defines` fallback, invalid layer `400`), `POST /api/patches/{slug}/resolve-conflict` with `extra_source_layers` merging `@vars` from both mods, and `49`-route / `49`-`operationId` inventory.
- `web/src/__tests__/Views.test.tsx`: Vitest smoke tests for `ManualMergeModal` Smart Field Merge interactions (choosing Left/Right/Both, switching to Raw tab, saving with `extra_source_layers`) and `supported=False` raw fallback.
- Full verification: `pytest -v`, `cd web && npm test && npx tsc --noEmit && npm run build`, and `python run.py --check`.
