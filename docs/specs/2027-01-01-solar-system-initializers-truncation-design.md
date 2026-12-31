# Design: `common/solar_system_initializers` Truncation Resolver & Patch Builder Safety (Q3B)

**Date:** 2027-01-01  
**Status:** Draft (revised after design review; pending final approval)  
**Target Area:** Resolver (`index/`), Patch Builder (`patch/`, `api/routers/patches.py`), Validation (`validate/`), API (`api/routers/`), Web UI (`web/src/`)

---

## 1. Intent & Background

In *Stellaris*, `common/solar_system_initializers` does not behave like an ordinary `FIOS` folder. The game reads `.txt` files in ASCII filename order, and when a later file defines a solar system initializer ID that an earlier loaded file already defined, the engine **stops reading the rest of that later file**. Every initializer defined after the duplicate in that file is silently dropped.

Today Codex models `common/solar_system_initializers` as plain `FIOS`:
- `resolve_world_index` resolves each object ID independently, so dropped tail systems still appear in `winning_objects` and can falsely beat later restoration files.
- Patch Builder allows object-level `!00_codex_<slug>.txt` new-file overrides in `common/solar_system_initializers`, which at runtime causes Stellaris to truncate the original file at the overridden system and delete every system defined after it.
- Baseline Audit's `vanilla_wins_fios` finding suggests *"Rename the mod file to sort alphabetically before Vanilla, or create a Codex patch"*, which causes the same truncation damage in this folder.

**Real-playset acceptance baseline:**
- Without the `compat-lost-systems` restoration patch: **160** `common/solar_system_initializers` files, **16** truncated, **53** distinct systems lost from **9** files.
- With the `compat-lost-systems` restoration patch (9 whole-file `tier="file"` entries named `~zz_codex_compat-lost-systems_*.txt`): **169** files, **16** truncated, **0** systems lost (Baseline Audit silent).

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- Model full engine-accurate cross-file truncation for `common/solar_system_initializers` in `resolve_world_index`.
- Surface genuinely lost systems (dropped tail systems not loaded by any other file) in Baseline Audit with clear attribution, deterministic evidence hashes, and truncation-safe advice.
- Keep shared dropped-tail keys visible in `ConflictRecord.timeline` and Catalog entity timelines with `status="truncated"` so users can see why a later file won, without inflating conflict, loss, or participant counts.
- Block object-level new-file patching for `common/solar_system_initializers` across backend, API, smart merge, staleness, and Web UI — by **tier, rule, category, and resolved target path** — while leaving all `tier="file"` entries (including new filenames) fully supported.
- Flag existing legacy object-level `FIOS` patch entries in `common/solar_system_initializers` as `rule_changed` in staleness checks.

### Non-Goals
- Do **not** relabel `common/solar_system_initializers` as `DUPL` or `MERGE`; it must remain first-wins across `script_impact.py`, `validate/candidates.py`, `validate/error_log.py`, `validate/baseline.py`, `validate/whatif.py`, `api/routers/mod_records.py`, and `api/routers/playsets.py`.
- Do **not** claim or model intra-file duplicate truncation (it is unverified whether Stellaris stops when one file defines the same system twice).
- Do **not** block deployment of already-saved legacy object entries **with a stored `target_filename`** at materialize time (`_resolve_entry_relpath` leaves them deployable; staleness surfaces them via the `rule_changed` badge). Legacy object entries with an **empty** `target_filename` still reach `choose_target_filename`, which raises `FilenameSelectionError` until given a `target_filename`, converted to `tier="file"`, or deleted.
- Do **not** change `CACHE_VERSION` or the layer manifest schema (`FileEntry.objects` is already extracted in source line order).
- Do **not** break the read-only Stellaris Advisor import surface (`tests/test_stellaris_advisor_surface.py`).

### Anti-Goals
- Never allow `POST /api/patches/{slug}/entries` or `PUT /api/patches/{slug}/entries/{entry_id}` to bypass the object-level block by passing `rule="LOAD_ORDER"`, `rule="LIOS"`, `rule="FIOS"`, or a `target_filename` that resolves under `common/solar_system_initializers/` (e.g. `category="common"`, `target_filename="solar_system_initializers/!00_new.txt"`).
- Never block or flag `tier="file"` entries in `common/solar_system_initializers` (including new filenames such as `~zz_codex_compat-lost-systems_*.txt`).
- Never let a definition in a dropped tail truncate a later file.
- Never let a top-level `inline_script` block act as a system key or trigger truncation.
- Never skip truncation when two definitions have identical `normalized_hash` (keep this behavior, noted in a code comment as an unverified engine assumption).
- Never count `status="truncated"` as an ordinary loss or conflict participant in `losing_layers`, `baseline.py`, `script_impact.py`, `whatif.py`, `api/state.py`, `api/routers/conflicts.py`, `api/routers/mod_records.py`, or `api/routers/playsets.py`.
- Never emit a Baseline Audit truncation warning when every dropped tail system is loaded by another file.

---

## 3. Approaches Considered

### Approach A — Dedicated `FIOS_TRUNCATE` rule + folder/path-level Patch Builder guard *(Selected)*
- Give `common/solar_system_initializers` its own rule string `FIOS_TRUNCATE` in `index/rules.py`, plus shared helpers `FIRST_WINS_RULES = frozenset({"FIOS", "FIOS_TRUNCATE"})` and `TRUNCATION_FOLDERS = frozenset({"common/solar_system_initializers"})`.
- Run a dedicated ASCII-basename file-order pass over active `FIOS_TRUNCATE` files inside `resolve_world_index` before object grouping.
- Map `FIOS_TRUNCATE` to `precedence_class == "blocked"` in `staleness.py` (so old `FIOS` entries automatically become `rule_changed`) and add `"FIOS_TRUNCATE"` to `NON_PATCHABLE_RULES` in the Web UI alongside folder checks.
- **Trade-off:** Requires updating the audited set of explicit `== "FIOS"` checks across backend and frontend, in exchange for an explicit, self-describing rule name across conflict timelines, filters, staleness, and UI badges.

### Approach B — Keep `rule == "FIOS"` with a `truncates_on_duplicate` flag on `RuleSpec` *(Rejected)*
- Avoids updating `== "FIOS"` checks, but `ConflictRecord.rule`, `PatchEntry.rule`, and UI badges would still say plain `FIOS`. `check_entry_staleness` could not rely on `precedence_class`, and every UI screen would have to duplicate folder checks without a distinct rule badge.

---

## 4. Detailed Design

### 4.1 Folder Rule & Shared Helpers (`stellaris_codex/index/rules.py`)
- Remove `"common/solar_system_initializers"` from `_FIOS_FOLDERS`.
- Add `"common/solar_system_initializers"` to `_BASE_RULES` as:
  ```python
  _BASE_RULES["common/solar_system_initializers"] = RuleSpec(
      "FIOS_TRUNCATE",
      "FIOS with file truncation: hitting a duplicate initializer stops reading the rest of the file. "
      "Truncation on identical copies and intra-file duplicates are not yet live-probed.",
  )
  ```
- Export helpers:
  - `FIRST_WINS_RULES: frozenset[str] = frozenset({"FIOS", "FIOS_TRUNCATE"})`
  - `TRUNCATION_FOLDERS: frozenset[str] = frozenset({"common/solar_system_initializers"})`
  - `is_truncation_folder(category_or_path: str) -> bool`: normalizes slashes/case/leading-trailing `/` and returns `True` if equal to or under any entry in `TRUNCATION_FOLDERS`.
- Update `tools/agent/check_rules_vs_wiki.py` next to the `common/traits` branch (`:124-125`) to expect `"FIOS_TRUNCATE"` for `"common/solar_system_initializers"`.

### 4.2 Data Model (`stellaris_codex/model/types.py`, `stellaris_codex/index/resolver.py`)
- Extend `ProvenanceEntry.status` literal in `model/types.py` (and `ProvenanceEntryDto["status"]` in `web/src/api/types.ts`) with `"truncated"`:
  ```python
  status: Literal[
      "winner",
      "overridden",
      "shadowed_by_file",
      "suppressed_by_replace_path",
      "truncated",
  ]
  ```
- Add a frozen dataclass `TruncatedFileRecord` (in `model/types.py` or `index/resolver.py`, re-exported from `resolver.py`):
  ```python
  @dataclass(frozen=True)
  class TruncatedFileRecord:
      category: str
      truncated_layer: int
      truncated_mod: str
      truncated_registry_id: str
      truncated_relpath: str
      trigger_key: str
      trigger_line: int
      earlier_layer: int
      earlier_mod: str
      earlier_registry_id: str
      earlier_relpath: str
      dropped_keys: tuple[str, ...]  # all non-inline_script object_ids after trigger_key in source order (deduplicated)
      lost_keys: tuple[str, ...]     # subset of dropped_keys that no file loaded anywhere
  ```
- Add `truncated_files: list[TruncatedFileRecord] = field(default_factory=list)` to `WorldIndex` (default empty list preserves backwards compatibility with callers/tests).
- Note on distinct lost counts: a system ID can appear in `lost_keys` of more than one truncated file, so any aggregate lost-system count across `WorldIndex.truncated_files` must count distinct IDs (`len({k for r in world_index.truncated_files for k in r.lost_keys})`).

### 4.3 Engine-Accurate Truncation Pass (`stellaris_codex/index/resolver.py`)
Inside `resolve_world_index`:

1. **`object_count`:** Keep existing semantics — count all parsed objects across `active_files` (including dropped tail objects).
2. **Collect active `FIOS_TRUNCATE` files** from `vfs_plan.active_files` (files whose `lookup_folder_rule` returns `"FIOS_TRUNCATE"` and that have non-empty `fe.objects`).
3. **Sort files in Stellaris load order:** by `(_basename_bytes(fe), -layer_idx, fe.relpath)`.
4. **Walk each file's `fe.objects` in source order (`start_line`):**
   - Maintain a flat `loaded_keys: dict[str, tuple[int, FileEntry, ObjectDef]]` mapping `object_id -> first_loaded_owner` for keys committed by **earlier files only** (only one category has `FIOS_TRUNCATE`).
   - Maintain `file_accepted: list[ObjectDef]` for the current file.
   - For each index `i`, `obj` in `enumerate(fe.objects)`:
     - **Skip `obj.object_id == "inline_script"`:** the parser (`formats/clausewitz.py:435,514`) already omits top-level `inline_script` blocks, so this is a lightweight defensive guard ensuring synthetic `FileEntry` objects never act as a system key, enter `loaded_keys`, or trigger truncation.
     - **If `obj.object_id` is not in `loaded_keys`:** append `obj` to `file_accepted`.
     - **If `obj.object_id` IS in `loaded_keys`:**
       - Truncation triggers here **even when `obj.normalized_hash` matches the earlier owner** (add an explicit code comment noting that truncation on identical copies is an unverified engine assumption kept intentionally).
       - The triggering `obj` itself still participates in `grouped[(category, obj.object_id)]` as an ordinary `overridden` contender so the triggering collision is recorded and diffable.
       - Every remaining object `tail_obj` in `fe.objects[i + 1 :]` (excluding `tail_obj.object_id == "inline_script"`) is **dropped**:
         - Not added to `file_accepted` or `loaded_keys` (so it cannot truncate any later file, nor enter `winning_objects`).
         - Recorded in `truncated_by_key[(category, tail_obj.object_id)].append((layer_idx, fe, tail_obj))` so if another file loads `tail_obj.object_id`, the truncated file attaches to that key's timeline with `status="truncated"`.
       - Record a pending truncation event (`dropped_keys = tuple(dict.fromkeys(o.object_id for o in tail_objects if o.object_id != "inline_script"))`) and `break` out of the file loop.
   - After scanning the file, commit every non-`inline_script` `obj` in `file_accepted` to `loaded_keys` via `setdefault` (so intra-file duplicates never trigger truncation), and add accepted objects to `grouped[(category, obj.object_id)]`.
5. **Grouping & conflict emission:**
   - The **existing generic grouping loop** (`resolver.py:69-78`) must **skip** files whose rule is `FIOS_TRUNCATE` so dropped tail objects are never grouped twice.
   - All `grouped[(category, obj_id)]` entries for `FIOS_TRUNCATE` resolve in the explicit `FIRST_WINS_RULES` branch (`min(entries, key=lambda e: (_basename_bytes(e[1]), -e[0], e[2].start_line))`), never falling through into `else: # UNKNOWN_DEFAULT`.
   - **1 loaded entry + 0 `truncated_by_key` entries:** add to `winning_objects` with `conflict_id=None`, no `ConflictRecord`.
   - **1 loaded entry + ≥1 `truncated_by_key` entries (the `sys_3` case):**
     - Emit a `ConflictRecord` with `winner_layer = loaded_entry[0]`, `losing_layers = ()`, `scope = "duplicate_ok"`, `identical = (len({e.normalized_hash for all timeline entries}) == 1)`, and `timeline` containing the loaded entry (`status="winner"`) plus the truncated entries (`status="truncated"`).
     - `resolution_reason` explains that earlier file(s) were truncated before reaching this key, so the winning file loaded it uncontested — and when `not identical`, explicitly states that the dropped copy differs and was not loaded.
     - `winning_objects[(category, obj_id)]` points to the loaded winner with `conflict_id=cid` and `layer_count=len(timeline)`.
   - **≥2 loaded entries (+ optional `truncated_by_key` entries):**
     - Compute `winner`, `scope`, `losing_layers`, and `identical` from **loaded entries only** (so `truncated` entries never turn a single-mod or vanilla-override case into `mod_conflict`, and never appear in `losing_layers`).
     - Include any `truncated_by_key` entries in `timeline` with `status="truncated"`.
     - If `(category, obj_id)` triggered truncation of one or more files, append a concise note to `resolution_reason` (e.g., `"; truncates 1 later file (2 tail systems dropped)"`).
     - `winning_objects[(category, obj_id)]` gets `layer_count=len(timeline)`.
6. **Finalize `TruncatedFileRecord.lost_keys`:**
   - After all files are scanned, compute `lost_keys = tuple(k for k in dropped_keys if k not in loaded_keys)`.
   - Store all `TruncatedFileRecord` items (sorted by `(truncated_relpath.lower(), trigger_key)`) on `WorldIndex.truncated_files`, including records where `lost_keys == ()`.

### 4.4 Baseline Audit, Validation & API Consumers
Dedicated advice constant (`TRUNCATION_ADVICE` / `TRUNCATION_BLOCK_REASON`):

> `"The game stops reading a file at the first system that an earlier file already defines, so a new file here can remove other systems. To restore lost systems without changing any winner, copy them into a file whose name sorts last (e.g. common/solar_system_initializers/~zz_restore.txt). To change which version wins, use full-file overrides under the original paths: put the version you want in the earliest file that defines the system, and remove that system from every later file."`

- **`stellaris_codex/validate/rules.py` & `stellaris_codex/validate/baseline.py`:**
  - **Optional `finding_id` discriminator:** Extend `make_finding_id(code, registry_ids, *, directed=False, discriminator: str | None = None)` and `_add_finding(..., discriminator: str | None = None)`. When `discriminator is None`, the payload is unchanged (`f"{code}:{ids}"`, preserving all existing finding IDs and triage ignores); when provided, the payload is `f"{code}:{ids}:{discriminator}"`.
  - **New finding `solar_system_initializer_truncation`:**
    - Iterate `world_index.truncated_files`; skip any record where `not rec.lost_keys`.
    - Emit one finding per truncated file with:
      - `code="solar_system_initializer_truncation"`, `severity="warning"`, `category="conflicts"`
      - `discriminator=rec.truncated_relpath.lower()`
      - `title`: names the truncated file and its mod (e.g., `f"Truncated solar system initializer file: {rec.truncated_relpath} ({rec.truncated_mod})"`)
      - `detail`: names the truncated file and its mod, the triggering system (`rec.trigger_key`), the earlier file and its mod (`rec.earlier_relpath`, `rec.earlier_mod`), and the lost systems (`len(rec.lost_keys)` + sample/list).
      - `registry_ids`: deduplicated tuple of non-vanilla IDs from `(rec.truncated_registry_id, rec.earlier_registry_id)`.
      - `suggested_action`: `TRUNCATION_ADVICE`.
      - `evidence_hash`: `make_evidence_hash("solar_system_initializer_truncation", rec.truncated_relpath.lower(), rec.trigger_key, sorted(rec.lost_keys))`.
  - **Update `vanilla_wins_fios`:**
    - Match `conflict.scope == "vanilla_wins" and conflict.rule in FIRST_WINS_RULES and not conflict.identical`.
    - Count only `entry.layer_index > 0 and entry.status == "overridden"` (never `entry.status == "truncated"`).
    - Split per mod into plain `FIOS` (`discriminator=None`, existing `suggested_action`) vs `FIOS_TRUNCATE` (`discriminator="FIOS_TRUNCATE"`, `suggested_action=TRUNCATION_ADVICE`, `evidence_hash=make_evidence_hash("vanilla_wins_fios", reg_id, "FIOS_TRUNCATE", sorted(keys))`).
    - *(Accepted consequence of the lost-only warning rule: when every dropped tail key in a truncated file is loaded by another file (`lost_keys == ()`), Baseline Audit emits no truncation warning even if a dropped copy differed from the loaded version. The differing copy is noted in the key's `resolution_reason` in Conflicts.)*
    - *(CHANGELOG note: if a mod's `vanilla_wins_fios` losses previously included `common/solar_system_initializers`, its plain-`FIOS` evidence hash changes, so an existing ignore can resurface once; if all of a mod's losses were initializer keys, its `finding_id` changes too because of `discriminator="FIOS_TRUNCATE"`.)*
- **`stellaris_codex/validate/script_impact.py`:**
  - Update `_select_strongest_loser` to check `rule in FIRST_WINS_RULES`.
  - Line 822 already filters `e.status == "overridden"`, excluding `status == "truncated"`.
  - When building `overridden_line_ranges` (~line 628), also add `(rec.trigger_line, sys.maxsize)` for each `rec` in `world_index.truncated_files` where `rec.truncated_layer > 0`, so dropped tail lines are not scanned as live script references.
- **`stellaris_codex/validate/error_log.py`:**
  - Add `"FIOS_TRUNCATE"` to `_SINGLE_WINNER_RULES`.
- **`stellaris_codex/validate/candidates.py`, `stellaris_codex/validate/whatif.py`, `stellaris_codex/api/state.py`:**
  - `candidates.py` skips only `("FILE_ONLY", "MERGE", "DUPL")`, so `FIOS_TRUNCATE` stays included.
  - `whatif.py:84`: change `"participant_count": len(conflict.timeline)` to count only entries whose `status != "truncated"`.
  - `state.py` (`_mod_win_loss_counts`) skips `scope in ("additive_merge", "duplicate_ok")` and reads `losing_layers`, so `truncated` entries never inflate counts.
- **API timeline consumers (skip `status == "truncated"`):**
  - `stellaris_codex/api/routers/conflicts.py:92` (loser filter): skip `e.status in ("winner", "truncated")`.
  - `stellaris_codex/api/routers/conflicts.py:138` (`_is_expected`): `losers = {e.layer_index for e in c.timeline if e.status != "truncated"} - {0, c.winner_layer}`.
  - `stellaris_codex/api/routers/mod_records.py:171` (pair win counts): skip `c.scope in ("additive_merge", "duplicate_ok")` and skip `e.status == "truncated"` when building `participants`.
  - `stellaris_codex/api/routers/playsets.py:974` (`_conflict_winner_and_participants`): skip `e.status == "truncated"` in the timeline loop.
- **Catalog entity timeline (`stellaris_codex/api/routers/catalog.py:170-179`):**
  - Include `"status": e.status` on each timeline entry (and `"status": "winner"` on the single-layer fallback).

### 4.5 Patch Builder Safety & Staleness
1. **`stellaris_codex/patch/materializer.py`:**
   - Export `TRUNCATION_BLOCK_REASON` (same wording as `TRUNCATION_ADVICE`).
   - Add `"FIOS_TRUNCATE"` to `_BLOCKED_OBJECT_RULES`.
   - Update `reject_blocked_object_rule(rule: str, category: str, *, resolved_relpath: str = "") -> None`:
     - Check truncation **first**: if `rule_upper == "FIOS_TRUNCATE"` or `is_truncation_folder(category)` or (resolved_relpath and `is_truncation_folder(resolved_relpath)`): raise `FilenameSelectionError(status_code=400, reason=TRUNCATION_BLOCK_REASON)`.
     - Next, reject `LOAD_ORDER` on object-tier entries: `if rule_upper == "LOAD_ORDER": raise FilenameSelectionError(status_code=400, reason="Rule 'LOAD_ORDER' is only valid for file-tier entries.")`. (File-tier callers do not call `reject_blocked_object_rule`.)
     - Otherwise if `rule_upper in _BLOCKED_OBJECT_RULES`: raise the existing `MERGE`/`DUPL`/`REPLACE_PATH` message.
   - In `choose_target_filename`: check `if rule_upper == "LOAD_ORDER": return _validate_safe_relpath(source_relpath)` **before** calling `reject_blocked_object_rule(rule, category)`, so file-tier callers work while object-tier callers cannot bypass via `LOAD_ORDER`.
   - Leave `_resolve_entry_relpath` unchanged for already-saved legacy entries with a stored `target_filename` so they remain deployable while flagged `rule_changed` by staleness. (Legacy entries with an **empty** `target_filename` fall through to `choose_target_filename` and raise until fixed, converted to `tier="file"`, or deleted.)
2. **`stellaris_codex/patch/entry_builder.py`:**
   - When `not is_file`: call `reject_blocked_object_rule(rule, conflict.category)` and, after resolving `target_filename`, also check the resolved path via `reject_blocked_object_rule(rule, conflict.category, resolved_relpath=_resolve_entry_relpath(entry, slug))` (or validate before returning). When `is_file` (`whole_file=True` or `conflict.tier == "file"`), `rule == "LOAD_ORDER"` and no object-tier block runs.
3. **`stellaris_codex/api/routers/patches.py`:**
   - **`POST /api/patches/{slug}/entries` (`create_patch_entry`):**
     - When `req.tier == "file"`: set `rule = "LOAD_ORDER"`, skip `reject_blocked_object_rule` (leave file-tier entries completely untouched, including custom `target_filename` like `common/solar_system_initializers/~zz_codex_compat-lost-systems_1.txt`).
     - When `req.tier == "object"`: call `reject_blocked_object_rule(rule, category)` **before** filename selection (refusing `LOAD_ORDER`, `FIOS_TRUNCATE`, `MERGE`, `DUPL`, `REPLACE_PATH`, and `common/solar_system_initializers`), and after constructing `entry` validate `_resolve_entry_relpath(entry, valid)` against `reject_blocked_object_rule(rule, category, resolved_relpath=resolved)` so `category="common"` + `target_filename="solar_system_initializers/!00_new.txt"` is also refused.
   - **`PUT /api/patches/{slug}/entries/{entry_id}` (`update_patch_entry`):**
     - When `existing.tier == "object"`:
       - Compute `previous_relpath` from `existing` (when `existing.target_filename.strip()` is non-empty) before applying edits.
       - If `req.rule is not None`: call `reject_blocked_object_rule(req.rule, existing.category)` (refusing `LOAD_ORDER`, `FIOS_TRUNCATE`, `MERGE`, `DUPL`, `REPLACE_PATH`, and truncation folders).
       - If `req.rule is not None` or (the resulting `_resolve_entry_relpath(existing, valid)` differs from `previous_relpath`): check `reject_blocked_object_rule(existing.rule, existing.category, resolved_relpath=resolved)`. This blocks `PUT` attempts that move an object entry into `common/solar_system_initializers/` while still allowing content-only saves on legacy entries (since `PatchBuilderView.tsx:609-612` always sends `target_filename` even when unchanged).
     - When `existing.tier == "file"`: leave `target_filename` / `content` updates unrestricted (existing `req.rule is not None` 400 stays).
4. **`stellaris_codex/patch/smart_merge.py`:**
   - In `_check_eligibility` (called by `build_merge_preview` at `:630`): check `is_truncation_folder(category)` (or `norm_rule == "FIOS_TRUNCATE"`) **before** `_BLOCKED_RULES`, returning `TRUNCATION_BLOCK_REASON` instead of the generic rule-not-eligible message. No redundant `_BLOCKED_RULES` entry is needed.
5. **`stellaris_codex/patch/staleness.py`:**
   - Add `"FIOS_TRUNCATE"` to `_BLOCKED` so `precedence_class("FIOS_TRUNCATE") == "blocked"`.
   - Legacy `tier="object"` entries in `common/solar_system_initializers` (`rule="FIOS"`, class `"first"`) vs live `FIOS_TRUNCATE` (class `"blocked"`) get `status="rule_changed"`, `live_rule="FIOS_TRUNCATE"`.
   - `tier="file"` entries in `common/solar_system_initializers` (including new filenames like `~zz_codex_compat-lost-systems_*.txt`) never enter the `entry.tier == "object"` rule check and never get `rule_changed`.

### 4.6 Web UI (`web/src/`)
- **`web/src/utils/patchRules.ts`:**
  - Add `"FIOS_TRUNCATE"` to `NON_PATCHABLE_RULES`.
  - Export `TRUNCATION_FOLDERS`, `TRUNCATION_BLOCK_REASON`, `isTruncationPatchTarget(rule, category)`, and `isNonPatchableObjectTarget(rule, category)`.
- **`web/src/api/types.ts`:**
  - Add `"truncated"` to `ProvenanceEntryDto["status"]`.
  - Add optional `status?: ProvenanceEntryDto["status"]` to `CatalogTimelineEntry` (`web/src/api/types.ts:849-856`).
- **`web/src/components/conflicts/ConflictRow.tsx`:**
  - Add `case "FIOS_TRUNCATE":` to `rulePillClass` (distinct rose/orange badge styling).
  - Update `inspectLabel` (line 132): use `c.tier === "object" && isNonPatchableObjectTarget(c.rule, c.category)` so truncation-folder object conflicts show `"Inspect Diff"` instead of `"Inspect / Patch"`.
- **`web/src/components/conflicts/ConflictFilterBar.tsx`:**
  - Add `{ value: "FIOS_TRUNCATE", label: "FIOS_TRUNCATE (Truncating)" }` to `RULE_OPTIONS`.
- **`web/src/components/ConflictDiffDrawer.tsx`:**
  - Add `case "truncated"` to `statusBadge`.
  - Compute `isUnsupportedObjectRule` via `conflict.tier === "object" && isNonPatchableObjectTarget(conflict.rule, conflict.category)`.
  - Display `TRUNCATION_BLOCK_REASON` when `isTruncationPatchTarget(conflict.rule, conflict.category)` is true.
- **`web/src/components/EntityInspectorDrawer.tsx`:**
  - Compute `nonPatchable` via `isNonPatchableObjectTarget(detail.rule, detail.category)` and show `TRUNCATION_BLOCK_REASON` when it's a truncation target.
  - Display a `"truncated"` badge on timeline entries where `entry.status === "truncated"` — checking `entry.status === "truncated"` **before** `entry.layer_index === detail.winner_layer` (`:372`) so a truncated entry on the winner's own layer never renders as `"Winner"`.
- **`web/src/views/PatchBuilderView.tsx`:**
  - `NON_PATCHABLE_RULES` includes `"FIOS_TRUNCATE"`, so legacy object entries show `"Folder no longer accepts object patches"`.
  - In the custom-entry form: detect truncation categories/paths for **both** `tier === "object"` (show `TRUNCATION_BLOCK_REASON` inline) and `tier === "file"` (show an inline note that `target_filename` must be a full relative path such as `common/solar_system_initializers/~zz_restore.txt`).
- Rebuild `stellaris_codex/static/` via `npm run build --prefix web` after lint and tests pass.

---

## 5. Verification Plan

### Backend Tests (`python -m pytest -q`)
- **Resolver (`tests/test_resolver.py`):**
  - `00_a.txt` (`sys_1`) + `01_b.txt` (`sys_1`, `sys_2`, `sys_3`) + `02_c.txt` (`sys_3`): `sys_2` absent from `winning_objects`; `02_c.txt` wins `sys_3` (`scope="duplicate_ok"`, `losing_layers=()`, `layer_count=2`, `identical` computed across timeline hashes, `01_b.txt` has `status="truncated"`); `TruncatedFileRecord` has `dropped_keys=("sys_2", "sys_3")`, `lost_keys=("sys_2",)`.
  - Later restoration file (`~zz_restore.txt` defining `sys_2`): `sys_2` loads, `lost_keys == ()`, Baseline Audit emits no truncation warning.
  - Identical copies of `sys_1` in `00_a.txt` and `01_b.txt`: still truncates `01_b.txt` and drops `sys_2`.
  - Dropped-tail non-propagation: `01_b.txt`'s dropped `sys_3` does not truncate `02_c.txt`'s `sys_4`.
  - Intra-file duplicate in `00_a.txt` does not trigger truncation.
  - Truncating file's basename sorts last (`zz_b.txt` vs `00_a.txt`): first-wins order still applies (does not fall into `UNKNOWN_DEFAULT` last-wins).
  - Mod file sorting before a Vanilla file truncates the layer-0 Vanilla file.
  - Restoration file that includes the trigger key is itself truncated.
  - Trigger key as the last object in a file: `dropped_keys == ()`, no Baseline Audit finding.
  - Key dropped by two files and loaded by none: no `ConflictRecord`.
  - Differing dropped-tail copy whose key is loaded elsewhere: `scope="duplicate_ok"`, `resolution_reason` notes the dropped copy differs, no Baseline Audit truncation warning when `lost_keys == ()`.
  - Top-level `inline_script` regression test confirming the parser omits it from `fe.objects` (and synthetic `FileEntry` with `inline_script` does not trigger truncation).
- **Baseline Audit, Script Impact & Routers:**
  - `solar_system_initializer_truncation` warning: names truncated file/mod, triggering key, earlier file/mod, lost systems, advice, unique `finding_id` per file, deterministic `evidence_hash`; silent when all dropped tail keys are restored; distinct lost-system count across multiple truncated files.
  - `vanilla_wins_fios`: `FIOS_TRUNCATE` gets truncation-safe advice and unique `finding_id` when a mod has both plain `FIOS` and `FIOS_TRUNCATE` losses; `status="truncated"` is not counted.
  - `script_impact.py`: dropped tail lines after `trigger_line` are skipped; `status="truncated"` is not counted as `overridden_dependency`.
  - `whatif.py`: `participant_count` excludes `status="truncated"`.
  - `conflicts.py` (loser filter & `_is_expected`), `mod_records.py` (pair win counts), `playsets.py` (participants), and `catalog.py` (`status` in timeline) all handle `status="truncated"` cleanly.
- **Patch Builder, Staleness & Routes (`tests/test_patch_materializer.py`, `tests/test_patch_entry_routes.py`, `tests/test_patch_staleness.py`, `tests/test_smart_merge.py`):**
  - Update `tests/test_patch_entry_routes.py:133` to expect refusal (HTTP 400 with truncation message) for `common/solar_system_initializers` (keep a plain `FIOS` folder like `common/scripted_variables` to retain `!00_` filename test coverage).
  - Refusal for `tier="object"` with `rule="LOAD_ORDER"`, `rule="LIOS"`, `rule="FIOS"`, or `category="common"` + `target_filename="solar_system_initializers/!00_new.txt"` on both `POST /entries` and `PUT /entries/{id}` (including `PUT` updating only `target_filename`).
  - Content-only `PUT` on a legacy `tier="object"` entry (sending its unchanged `target_filename`) succeeds without HTTP 400.
  - `tier="file"` entry in `common/solar_system_initializers` with a full relpath (`target_filename="common/solar_system_initializers/~zz_codex_compat-lost-systems_1.txt"`) saves, materializes **at that exact path under `mod_tree/`**, deploys, and does **not** get `rule_changed` staleness.
  - Legacy `tier="object"` entry with `rule="FIOS"` in `common/solar_system_initializers` gets `status="rule_changed"`, `live_rule="FIOS_TRUNCATE"` (and still deploys if it has a stored `target_filename`).
  - `smart_merge.build_merge_preview` / `_check_eligibility` returns `supported=False` with `TRUNCATION_BLOCK_REASON`.
- **Real-playset & live-engine acceptance check (manual/smoke):**
  - Resolver arithmetic check: without `compat-lost-systems`, 160 files / 16 truncated / 53 distinct lost systems from 9 files; with `compat-lost-systems`, 169 files / 16 truncated / 0 lost systems / 0 truncation warnings.
  - Live game / `error.log` probe: confirm at least one reported lost system is absent without the restoration patch and present with it, and probe one identical-copy duplicate file in `common/solar_system_initializers/` to verify or update the identical-copy truncation assumption in `RuleSpec`.
- **Advisor Surface, Wiki Check & Lint:** `ruff check stellaris_codex tests`, `tests/test_stellaris_advisor_surface.py`, and `tools/agent/check_rules_vs_wiki.py`.

### Frontend Tests & Build
- `npm run lint --prefix web`
- `npm test --prefix web` (unit tests for `isNonPatchableObjectTarget`, `ConflictRow` badge + label, `ConflictFilterBar` `FIOS_TRUNCATE` option, `ConflictDiffDrawer` `truncated` badge + banner, `EntityInspectorDrawer` `truncated` timeline label taking precedence over `Winner` + message, `PatchBuilderView` `FIOS_TRUNCATE` staleness + file-tier relpath hint).
- `npm run build --prefix web` and commit rebuilt `stellaris_codex/static/`.

### Documentation
- `CHANGELOG.md` under `## [Unreleased]` (including: object-tier `rule="LOAD_ORDER"` refused; conflicts in `common/solar_system_initializers` changing scope/fingerprint so earlier acceptances drop; splitting `vanilla_wins_fios` for `FIOS_TRUNCATE` changing the plain-`FIOS` evidence hash and finding ID when a mod's losses include or are solely initializer keys).
- `README.md` (`:52`, `:109`, `:115`) to document `FIOS_TRUNCATE` in the Patch Builder guard list, Tier 2 folder rules, and filename-adjustment note.
- `ARCHITECTURE.md:20` to include `FIOS_TRUNCATE` in the Tier 2 rule list.
- `stellaris_codex/model/types.py:123` to update the `duplicate_ok` docstring for truncated-only shares.
