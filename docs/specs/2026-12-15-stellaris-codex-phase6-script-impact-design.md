# Sub-project 6: Script Breakage & Reference Impact Analyzer — Design Specification

**Date:** 2026-12-15
**Status:** Finalized after Pass 2 empirical review by GLM
**Parent Project:** Stellaris Codex (local repository)
**Roadmap Context:** Phase 6 of the Phases 5–8 roadmap

---

## Goal & Scope

Detect high-signal script breakage in active modlists without modifying `CACHE_VERSION` (`CACHE_VERSION = 1` stays untouched) or slowing down startup/baseline validation (**Approach A: On-demand, lock-free epoch-cached analyzer**).

Empirical testing against a 114-mod playset and Stellaris's `error.log` directly validated **missing `inline_script` files** (`140/141` engine-reported names) and **missing technology references** (`40/40` engine-reported names), while **dropped flags/variables/events inside Tier-1 & Tier-2 overrides** catch silent runtime script breakage that `error.log` does not report at load time. Accordingly, the analyzer combines:

1. **`missing_reference` (`error`)** — validated missing-target checks across active mod `.txt` files (`layer_index > 0`):
   - Missing `inline_script` files under `common/inline_scripts/<script>.txt` reachable via BFS from active non-inline `.txt` scripts (so unreachable/orphan inline scripts do not emit false positives); a call whose preceding comment says it is there for compatibility with other mods is not reported.
   - Missing technology IDs in `prerequisites` (skipping `OR`/`NOR`/`AND`/`NOT` grouping tokens), `has_technology`, and `give_technology` (suppressed if already reported as a Tier-1 `broken_reference` for that mod).
2. **`broken_reference` (`error`)** — self-owned symbols defined in a Tier-1 shadowed file (excluding `localisation/*` and `common/inline_scripts/*`) that are absent from `world_index.winning_objects` and still referenced by Mod A's surviving scripts.
3. **`dropped_producer` (`warning`)** — **Tier-1 whole-file replacements and non-identical Tier-2 overrides** (`affected_layer > 0`, `winning_layer > 0`, `affected_layer != winning_layer`) where Mod B's winning block no longer directly sets a `set_*_flag`, `set_variable`/`change_variable`, or chained `*_event` that Mod A's losing block set and Mod A's surviving scripts still consume.
4. **`overridden_dependency` (`info`)** — non-vanilla-originated, non-identical Tier-2 overrides (`affected_layer != winning_layer`) where Mod A's surviving scripts still reference `(category, object_id)`, grouped by `(affected_mod -> winning_mod)` in `override_groups` so expected compatibility/bug-fix patch pairs do not bury errors and warnings.

### Non-Goals
- **Vanilla-only broken references:** Active files belonging solely to `layer_index == 0` (vanilla) are not flagged for `missing_reference` or `overridden_dependency`.
- **Dynamic `$PARAM$` / runtime `inline_script` expansion:** Tokens containing `$` or `@var` placeholders are skipped cleanly rather than expanded or emitted as false positives.
- **Unreached missing reference families (not wanted; the maintainer closed these on 2026-12-26):** Static modifiers, scripted effects/triggers, `@variables`, and script values reported in `error.log` are out of scope.
- **Asset / texture / GUI references:** Missing `.dds`, `.wav`, entity locators, or interface sprites are out of scope.
- **Corrupted syntax files:** Unbalanced braces or malformed Clausewitz files are reported by `parse_warnings`, not re-parsed as reference breakages.
- **Static proof of indirect producers:** Because `dropped_producer` compares direct statements in the losing block vs. the winning block (with `inline_script` calls in the winning block expanded), a winner that delegates flag/variable setup indirectly through a helper `scripted_effect` is noted as *"not set directly in the winning block"*.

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
    finding_id: str      # sha256(f"{kind}:{affected_registry_id}:{winning_registry_id}:{category}:{symbol}")[:16]
    kind: Literal["missing_reference", "broken_reference", "dropped_producer", "overridden_dependency"]
    severity: Literal["error", "warning", "info"]
    tier: Literal["file", "object", "script"]
    rule: str            # "LOAD_ORDER", "REPLACE_PATH", "LIOS", "FIOS", "UNKNOWN_DEFAULT", or "MISSING_REF"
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

@dataclass(frozen=True)
class OverrideImpactGroup:
    affected_registry_id: str
    affected_mod: str
    winning_registry_id: str
    winning_mod: str
    finding_count: int
    symbols: list[str]   # up to 20 sample symbols

@dataclass
class ScriptImpactReport:
    scanned: bool
    playset_slug: str | None
    generated_at: str
    elapsed_ms: int
    affected_mod_count: int
    scanned_file_count: int
    truncated: bool
    total_findings: int  # total count BEFORE the 500-finding cap (`truncated = total_findings > 500`)
    summary: dict[str, int]
    override_groups: list[OverrideImpactGroup]
    findings: list[ScriptImpactFinding]      # capped at 500 findings
```

`summary` and `override_groups` are computed across **all** findings **before** truncating `findings` to 500. `summary` keys: `total`, `errors`, `warnings`, `infos`, `missing_reference`, `broken_reference`, `dropped_producer`, `overridden_dependency`. Findings are sorted by severity (`error` > `warning` > `info`), `call_site_count` descending, `affected_mod`, and `symbol`.

---

## 2. Static Extraction & Detection Rules

All tokenization reuses `_tokenize_clausewitz` from `stellaris_codex/formats/clausewitz.py`. Within a single `analyze_script_impact()` run, decoded file text is cached in-memory per `(layer_index, relpath)` so comparing multiple blocks in the same file never re-reads disk or zip archives. Filename sorting reuses `_basename_bytes` imported from `stellaris_codex.index.resolver`.

### 2.1 Candidate Identification
1. **Shadowed mod objects (Tier 1):** From `world_index.conflicts` with `tier == "file"` and `not identical`, collect losing `layer_index > 0` files (`affected_layer != winning_layer`, excluding `localisation/*` and `common/inline_scripts/*`) where `FileEntry.objects` defines objects under `_CLAUSEWITZ_ROOTS`.
   - Symbols absent from `world_index.winning_objects` become `broken_reference` candidates.
   - Symbols that still exist in `world_index.winning_objects` (e.g., Mod B replaced the whole file and re-defined the same object ID) become **Tier-1 `dropped_producer` candidates** comparing Mod A's shadowed block against Mod B's winning block.
2. **Overridden mod objects (Tier 2):** From `world_index.conflicts` with `tier == "object"` (`not identical` and `rule not in {"MERGE", "DUPL"}`, excluding `localisation/*` and `common/inline_scripts/*`), collect losing `layer_index > 0` entries where `winning_layer > 0` and `affected_layer != winning_layer`.
   - When Mod A has multiple losing entries in the same `(category, object_id)` group, deterministically select Mod A's strongest losing entry using the folder's precedence rule (`LIOS`/`UNKNOWN_DEFAULT`: max `(_basename_bytes, layer)`; `FIOS`: min `(_basename_bytes, -layer)`) and compare against the single `"winner"` entry.
   - Skip objects that also have a vanilla (`layer_index == 0`) definition for `overridden_dependency` so routine vanilla overhauls do not flood info findings.

### 2.2 Validated Reference, Inline-Script & Consumer Extraction
Skip any token containing `$`, starting with `@`, or matching boolean/logic/keyword literals (`yes`, `no`, `none`, `all`, `or`, `nor`, `and`, `not`, `random_common`, `all_negative`).

- **Reachable `inline_script` BFS & technology checks (for `missing_reference`):**
  - Seed BFS from all active non-inline `.txt` files (`layer_index > 0` under `_CLAUSEWITZ_ROOTS` excluding `common/inline_scripts/*`), then follow referenced `common/inline_scripts/<path>.txt` files that exist in `world_index.active_files` (skipping unreachable/orphan inline scripts).
  - `inline_script = <path>` or `inline_script = { script = <path> ... }`: normalize `<path>` to `common/inline_scripts/<path_without_dot_txt>.txt` (lowercased) and check existence in `world_index.active_files`.
  - Inside active mod files (`layer_index > 0`), check `prerequisites = { ... }` (skipping `OR`/`NOR`/`AND`/`NOT` grouping tokens), `has_technology = <id>`, and `give_technology = <id>` / `give_technology = { tech = <id> }` against `("common/technology", id)` in `world_index.winning_objects`. Suppress `missing_reference` if the same `(affected_registry_id, "common/technology", id)` is already emitted as `broken_reference`.
- **Surviving `.txt` files of affected mods (for `broken_reference`, `dropped_producer`, `overridden_dependency`):**
  - **Typed references:** `has_technology`/`give_technology`/`prerequisites` (`common/technology`), `has_building`/`add_building` (`common/buildings`), `has_civic`/`has_valid_civic` (`common/governments/civics`), `has_trait`/`add_trait`/`remove_trait` (`common/traits`), `has_tradition` (`common/traditions`), `has_ascension_perk` (`common/ascension_perks`), `has_edict` (`common/edicts`), `has_district` (`common/districts`).
  - **Event invocations:** Use `clausewitz.py`'s exact event rule (`key == "event" or key.endswith("_event")`) with `{ id = <event_id> ... }` -> `events`.
  - **Direct scripted trigger / effect calls:** `ATOM = yes|no` or `ATOM = { ... }` where `ATOM` matches one of that mod's shadowed/overridden `common/scripted_triggers` or `common/scripted_effects` IDs.
  - **Flag & variable consumers:** `has_*_flag = <flag>` (including `{ flag = <flag> }`), scalar `is_variable_set = <var>`, and `check_variable = { which = <var> ... }`.

### 2.3 Producer Extraction (`dropped_producer`)
For every Tier-1 or Tier-2 `(losing_entry, winning_entry)` pair where `affected_layer > 0`, `winning_layer > 0`, and `affected_layer != winning_layer`:
- Extract direct producers from Mod A's losing block vs. Mod B's winning block:
  - `set_*_flag = <flag>` or `set_*_flag = { flag = <flag> ... }`,
  - `set_variable` / `change_variable` `{ which = <var> ... }`,
  - Chained event calls (`key == "event" or key.endswith("_event")` with `{ id = <event_id> ... }`).
- Emit `dropped_producer` (`warning`) when producer `P` is present in Mod A's losing block, **not set directly in Mod B's winning block** (after expanding `inline_script` calls and quoted `code` parameters in the winning block), and Mod A's surviving scripts still consume `P` (or `<event_id>` still exists in `winning_objects`).

---

## 3. State Caching & REST API

- **`stellaris_codex/api/state.py`:**
  - Add `script_impact_report: ScriptImpactReport | None = None` and `_script_impact_epoch: int = 0` on `CodexState` (cleared and incremented inside `resolve_active()`).
- **`stellaris_codex/api/routers/validate.py`:**
  - `GET /api/validate/script-impact`: returns cached `ScriptImpactReport` or `{"scanned": False, ...}` if not yet scanned.
  - `POST /api/validate/script-impact/scan`: snapshots `world_index`, `playset_slug`, and `_script_impact_epoch` under `state._lock`, executes `analyze_script_impact(...)` **outside `state._lock`**, caches result if epoch still matches, and returns `ScriptImpactReport`.
- **`tests/test_api.py`:**
  - Update `test_api_route_table_order_and_operation_ids` for the `48` `/api/*` routes and `48` unique OpenAPI `operationId`s.

---

## 4. Web UI (`web/`)

- **`web/src/api/types.ts` & `client.ts`:** Add `ScriptCallSiteDto`, `ScriptImpactFindingDto`, `OverrideImpactGroupDto`, `ScriptImpactReportDto`, and `fetchScriptImpact()` / `scanScriptImpact()`.
- **`web/src/components/ScriptImpactPanel.tsx`:** Dedicated panel rendered by the new **Script Impact** sub-tab (`"script-impact"`) inside `ValidateView.tsx`:
  - Summary KPI strip (`Missing Refs`, `Broken Self-Refs`, `Dropped Flags/Vars`, `Overridden Deps`) + **Scan Script Impact** button (auto-fetches cached report on mount).
  - Filters for severity (`all` / `error` / `warning` / `info`), affected mod, winning mod, and search text.
  - Pre-grouped **Override Impact Summary** section (`override_groups`: `affected_mod -> winning_mod` with symbol count) so compat/bug-fix patch overrides stay compact and do not bury errors/warnings.
  - Expandable call-site rows (`relpath:line` + context), **Inspect Mod** (`onInspectMod`), and **View Conflicts** (`onJumpToConflicts(affected_registry_id)`).
- **Vitest:** Add smoke coverage for `ScriptImpactPanel` in `web/src/__tests__/Views.test.tsx`.

---

## 5. Verification Criteria

- `tests/test_script_impact.py`: covers `missing_reference` (`inline_script` BFS reachability & orphan skipping, `prerequisites` skipping `OR`/`AND`/`has_technology`/`give_technology`, dedup against `broken_reference`), `broken_reference`, Tier-1 & Tier-2 `dropped_producer` (flags, scalar `is_variable_set`, `check_variable`, chained events, `affected_layer != winning_layer` self-conflict exclusion, multi-file deterministic selection), `overridden_dependency` + pre-cap `override_groups`, `$PARAM$` / `@var` / keyword skipping, `common/inline_scripts` exclusion from object candidates, vanilla-originated filtering, and `.zip` mod layers.
- `tests/test_api.py`: covers `GET /api/validate/script-impact`, `POST /api/validate/script-impact/scan`, epoch invalidation on playset switch, and updated 48-route + 48-`operationId` inventory.
- Full verification: `pytest -v`, `cd web && npm test && npx tsc --noEmit && npm run build`, and `python run.py --check`.
