# Sub-project 6: Script Breakage & Reference Impact Analyzer — Design Specification

**Date:** 2026-12-15
**Status:** Draft (awaiting user approval)
**Parent Project:** Stellaris Codex (`E:\Projects\Stellaris Codex`)
**Roadmap Context:** Phase 6 of the Phases 5–8 roadmap

---

## Goal & Scope

Evaluate whether overriding a mod's files or Clausewitz objects breaks that mod's own surviving scripts—without modifying `CACHE_VERSION` (`CACHE_VERSION = 1` stays untouched) or slowing down startup/baseline validation (**Approach A: On-demand, lock-free epoch-cached analyzer**).

To keep false positives near zero, the analyzer focuses strictly on **self-owned breakage**:
- Records originally defined by Mod A (`layer_index > 0`),
- Shadowed (Tier 1 `LOAD_ORDER` / `REPLACE_PATH`) or overridden (Tier 2 non-identical `LIOS` / `FIOS` / `UNKNOWN_DEFAULT`) by another mod,
- While Mod A's own **surviving** `.txt` scripts still reference those symbols or consume flags/variables that Mod A's losing block produced.

Dynamic `$PARAM$` / parameterized `inline_script` tokens containing `$` are skipped rather than emitting false positives.

---

## 1. Data Model (`stellaris_codex/validate/script_impact.py`)

```python
@dataclass(frozen=True)
class ScriptCallSite:
    relpath: str
    line: int
    context: str

@dataclass(frozen=True)
class ScriptImpactFinding:
    finding_id: str
    kind: Literal["broken_reference", "dropped_producer", "overridden_dependency"]
    severity: Literal["error", "warning", "info"]
    affected_layer: int
    affected_mod: str
    affected_registry_id: str
    winning_layer: int
    winning_mod: str
    winning_registry_id: str
    category: str
    symbol: str
    conflict_id: str | None
    source_relpath: str
    title: str
    detail: str
    call_site_count: int
    sample_call_sites: list[ScriptCallSite]  # capped at 5 per finding

@dataclass
class ScriptImpactReport:
    scanned: bool
    elapsed_ms: int
    affected_mod_count: int
    scanned_file_count: int
    truncated: bool
    total_findings: int
    summary: dict[str, int]
    findings: list[ScriptImpactFinding]      # capped at 500 findings
```

`summary` keys: `total`, `errors`, `warnings`, `infos`, `broken_reference`, `dropped_producer`, `overridden_dependency`. Findings are sorted by severity (`error` > `warning` > `info`), `call_site_count` descending, `affected_mod`, and `symbol`.

---

## 2. Static Extraction & Detection Rules

All tokenization reuses `_tokenize_clausewitz` from `stellaris_codex/formats/clausewitz.py`.

### 2.1 Candidate Identification (Zero Vanilla Overhead)
1. **Shadowed mod objects (Tier 1):** From `world_index.conflicts` with `tier == "file"` (excluding `identical == True`), collect losing `layer_index > 0` files where the losing `FileEntry.objects` contains objects under `_CLAUSEWITZ_ROOTS`. Check which `(category, object_id)` pairs are now **absent** from `world_index.winning_objects`.
2. **Overridden mod objects (Tier 2):** From `world_index.conflicts` with `tier == "object"` (excluding `identical == True` and `rule in {"MERGE", "DUPL"}`), collect non-winning `layer_index > 0` entries. Skip objects that also exist in vanilla (`layer_index == 0`) so routine vanilla overhauls do not flood `overridden_dependency`.

Only `layer_index > 0` mods that appear as a loser in (1) or (2) have their surviving `.txt` files (`world_index.active_files` matching `_CLAUSEWITZ_ROOTS`) scanned.

### 2.2 Reference & Consumer Extraction (Surviving Scripts)
For each affected mod, scan its surviving `.txt` files once via `_tokenize_clausewitz`:
- **Typed key-value references:**
  - `has_technology` / `give_technology` -> `common/technology`
  - `has_building` / `add_building` -> `common/buildings`
  - `has_civic` / `has_valid_civic` -> `common/governments/civics`
  - `has_trait` / `add_trait` / `remove_trait` -> `common/traits`
  - `has_tradition` -> `common/traditions`
  - `has_ascension_perk` -> `common/ascension_perks`
  - `has_edict` -> `common/edicts`
  - `has_district` -> `common/districts`
  - `has_modifier` / `add_modifier` (`modifier = <id>`) -> `common/static_modifiers`
- **Event invocations:** `country_event`, `planet_event`, `fleet_event`, `ship_event`, `pop_event`, `system_event`, `leader_event`, `situation_event`, `observer_event` `{ id = <event_id> ... }` -> `events`.
- **Direct scripted trigger / effect calls:** `ATOM = yes|no` or `ATOM = { ... }` where `ATOM` matches one of that mod's shadowed/overridden `common/scripted_triggers` or `common/scripted_effects` IDs.
- **Flag & variable consumers:** `has_*_flag = <flag>` (`has_country_flag`, `has_planet_flag`, `has_global_flag`, `has_star_flag`, `has_fleet_flag`, `has_leader_flag`, `has_pop_flag`, `has_megastructure_flag`, `has_ambient_object_flag`, `has_deposit_flag`, `has_archaeological_site_flag`, `has_first_contact_flag`, `has_spy_network_flag`, `has_espionage_operation_flag`, `has_situation_flag`, `has_astral_rift_flag`) and `check_variable` / `is_variable_set` (`{ which = <var> ... }`).

### 2.3 Producer Extraction & Three Detectors
1. **`broken_reference` (`error`):**
   - A `(category, object_id)` defined in Mod A's shadowed file is **absent** from `world_index.winning_objects`, and Mod A's surviving `.txt` scripts reference `(category, object_id)`.
2. **`dropped_producer` (`warning`):**
   - For non-identical Tier-2 conflicts where Mod A (`layer > 0`) lost `(category, object_id)` to Mod B (`layer > 0`), extract producers from Mod A's losing block vs. Mod B's winning block (`read_layer_lines`):
     - `set_*_flag = <flag>` or `set_*_flag = { flag = <flag> ... }`,
     - `set_variable` / `change_variable` `{ which = <var> ... }`,
     - Chained `*_event = { id = <event_id> ... }`.
   - Emit `dropped_producer` when a producer `P` present in Mod A's losing block is **absent** from Mod B's winning block **and** Mod A's surviving scripts still consume `P` (or for chained events, `<event_id>` is still active in `winning_objects`).
3. **`overridden_dependency` (`info`):**
   - For non-vanilla-originated, non-identical Tier-2 conflicts where Mod A (`layer > 0`) lost `(category, object_id)` to Mod B (`layer > 0`), emit `overridden_dependency` if Mod A's surviving `.txt` scripts reference `(category, object_id)`.

---

## 3. State Caching & REST API

- **`stellaris_codex/api/state.py`:**
  - Add `script_impact_report: ScriptImpactReport | None = None` and `_script_impact_epoch: int = 0` on `CodexState` (cleared and incremented inside `resolve_active()`).
- **`stellaris_codex/api/routers/validate.py`:**
  - `GET /api/validate/script-impact`: returns cached `ScriptImpactReport` or `{"scanned": False, "elapsed_ms": 0, "affected_mod_count": 0, "scanned_file_count": 0, "truncated": False, "total_findings": 0, "summary": {...}, "findings": []}`.
  - `POST /api/validate/script-impact/scan`: snapshots `world_index` and `_script_impact_epoch` under `state._lock`, executes `analyze_script_impact(world_index)` **outside `state._lock`**, caches result if epoch still matches, and returns `ScriptImpactReport`.
- **`tests/test_api.py`:**
  - Update `test_api_route_table_order_and_operation_ids` to include `GET /api/validate/script-impact` and `POST /api/validate/script-impact/scan` (`48` `/api/*` routes).

---

## 4. Web UI (`web/`)

- **`web/src/api/types.ts` & `client.ts`:** Add `ScriptCallSiteDto`, `ScriptImpactFindingDto`, `ScriptImpactReportDto`, and `fetchScriptImpact()` / `scanScriptImpact()`.
- **`web/src/components/ScriptImpactPanel.tsx`:** Dedicated panel rendered by the new **Script Impact** sub-tab (`"script-impact"`) inside `ValidateView.tsx`:
  - Summary KPI strip (`Broken References`, `Dropped Flags/Vars`, `Overridden Dependencies`, `Affected Mods`) + **Scan Script Impact** button (auto-fetches cached report on mount).
  - Filters for severity (`all` / `error` / `warning` / `info`), affected mod, winning mod, and search text.
  - Expandable call-site rows showing `relpath:line` and script context, plus **Inspect Mod** and **View Conflict** jump actions.
- **Vitest:** Add smoke coverage for `ScriptImpactPanel` in `web/src/__tests__/Views.test.tsx`.

---

## 5. Verification Criteria

- `tests/test_script_impact.py`: covers `broken_reference`, `dropped_producer` (flags, variables, chained events), `overridden_dependency`, `$PARAM$` skipping, vanilla-originated filtering, identical-override skipping, and `.zip` archive mod layers.
- `tests/test_api.py`: covers `GET /api/validate/script-impact`, `POST /api/validate/script-impact/scan`, epoch invalidation on playset switch, and updated 48-route inventory.
- Full verification: `pytest -v`, `cd web && npm test && npx tsc --noEmit && npm run build`, and `python run.py --check`.
