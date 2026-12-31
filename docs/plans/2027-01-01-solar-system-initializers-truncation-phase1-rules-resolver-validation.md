# Phase 1 Plan: `FIOS_TRUNCATE` Rule, Resolver Truncation Pass, Validation & API Consumers

**Spec:** `docs/specs/2027-01-01-solar-system-initializers-truncation-design.md`  
**Scope:** Backend rule, data model, resolver truncation algorithm, validation/audit consumers, API router timeline filters, wiki rule checker, and unit tests.  
**Out of scope for Phase 1:** Patch Builder safety (`materializer.py`, `entry_builder.py`, `api/routers/patches.py`, `smart_merge.py`, `staleness.py` → Phase 2), Web UI + static rebuild + CHANGELOG/README/ARCHITECTURE (→ Phase 3).

---

## Step 1: Rule Definition, Helpers & Wiki Check
1. **`stellaris_codex/index/rules.py`:**
   - Remove `"common/solar_system_initializers"` from `_FIOS_FOLDERS`.
   - Add `"common/solar_system_initializers"` to `_BASE_RULES`:
     ```python
     _BASE_RULES["common/solar_system_initializers"] = RuleSpec(
         "FIOS_TRUNCATE",
         "FIOS with file truncation: hitting a duplicate initializer stops reading the rest of the file. "
         "Truncation on identical copies and intra-file duplicates are not yet live-probed.",
     )
     ```
   - Export:
     - `FIRST_WINS_RULES: frozenset[str] = frozenset({"FIOS", "FIOS_TRUNCATE"})`
     - `TRUNCATION_FOLDERS: frozenset[str] = frozenset({"common/solar_system_initializers"})`
     - `def is_truncation_folder(category_or_path: str) -> bool:` normalizing `\`→`/`, stripping leading/trailing `/`, lowercasing, and returning `True` if equal to or starting with `f"{folder}/"` for any `folder` in `TRUNCATION_FOLDERS`.
2. **`tools/agent/check_rules_vs_wiki.py`:**
   - Right after `if folder == "common/traits": ...` (`:124-125`), add:
     ```python
     elif folder == "common/solar_system_initializers":
         expected = "FIOS_TRUNCATE"
     ```

---

## Step 2: Data Model (`stellaris_codex/model/types.py`)
1. Extend `ProvenanceEntry.status` literal to include `"truncated"`:
   ```python
   status: Literal[
       "winner",
       "overridden",
       "shadowed_by_file",
       "suppressed_by_replace_path",
       "truncated",
   ]
   ```
2. Update `ConflictRecord` docstring for `duplicate_ok` (`:123`): note it also covers `FIOS_TRUNCATE` keys with a single loaded winner and one or more truncated later/earlier definitions.
3. Add frozen dataclass `TruncatedFileRecord`:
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
       dropped_keys: tuple[str, ...]
       lost_keys: tuple[str, ...]
   ```
   (Re-export `TruncatedFileRecord` from `stellaris_codex/index/resolver.py`.)

---

## Step 3: Resolver Truncation Pass (`stellaris_codex/index/resolver.py`)
1. Import `FIRST_WINS_RULES` from `stellaris_codex.index.rules` and `TruncatedFileRecord` from `stellaris_codex.model.types`.
2. Add `truncated_files: list[TruncatedFileRecord] = field(default_factory=list)` to `WorldIndex`.
3. Keep `object_count` counting all parsed objects across `vfs_plan.active_files`.
4. **Separate `FIOS_TRUNCATE` files from the generic grouping loop:**
   - In the `for relpath, (layer_idx, fe) in vfs_plan.active_files.items():` loop (`:69-78`):
     - Always add `len(fe.objects)` to `object_count`.
     - If `rule_spec.rule == "FILE_ONLY"`: `continue`.
     - If `rule_spec.rule == "FIOS_TRUNCATE"`: append `(layer_idx, fe, category, rule_spec)` to `truncate_files` and `continue` (do **not** add to `grouped` here so dropped tail objects are never grouped twice).
     - All other rules proceed as before.
5. **Run ASCII-basename file-order truncation pass over `truncate_files`:**
   - Sort `truncate_files` by `(_basename_bytes(fe), -layer_idx, fe.relpath)`.
   - Maintain:
     - `loaded_keys: dict[str, tuple[int, FileEntry, ObjectDef]] = {}` (flat dict; only committed by earlier files)
     - `truncated_by_key: dict[tuple[str, str], list[tuple[int, FileEntry, ObjectDef, RuleSpec]]] = defaultdict(list)`
     - `truncations_by_trigger: dict[tuple[str, str], list[tuple[str, int]]] = defaultdict(list)` (tracks `(truncated_relpath, len(dropped_keys))` for `resolution_reason`)
     - `pending_truncations: list[dict[str, Any]] = []`
   - For each `(layer_idx, fe, category, rule_spec)` in sorted `truncate_files`:
     - `file_accepted: list[ObjectDef] = []`
     - Walk `i, obj` in `enumerate(fe.objects)`:
       - If `obj.object_id == "inline_script"`: continue (defensive guard; parser already omits top-level `inline_script`).
       - If `obj.object_id not in loaded_keys`:
         - `file_accepted.append(obj)`
       - Else (duplicate of a key loaded by an earlier file):
         - Note comment: `# Truncation on identical copies is an unverified engine assumption kept intentionally.`
         - `file_accepted.append(obj)` (triggering object still joins `grouped` as an `overridden` contender)
         - `tail_objs = [o for o in fe.objects[i + 1 :] if o.object_id != "inline_script"]`
         - `dropped_keys = tuple(dict.fromkeys(o.object_id for o in tail_objs))`
         - For each `tail_obj` in `tail_objs`: append `(layer_idx, fe, tail_obj, rule_spec)` to `truncated_by_key[(category, tail_obj.object_id)]`.
         - Record pending truncation with `earlier_layer, earlier_fe, _ = loaded_keys[obj.object_id]`, `truncated_relpath = fe.relpath` (normalized lowercase POSIX; matches `script_impact.py` keying), `trigger_key = obj.object_id`, `trigger_line = obj.start_line`, `dropped_keys`.
         - Append `(fe.display_path, len(dropped_keys))` to `truncations_by_trigger[(category, obj.object_id)]`.
         - `break`
     - Commit accepted objects **after** scanning the file:
       - For `obj` in `file_accepted`:
         - `loaded_keys.setdefault(obj.object_id, (layer_idx, fe, obj))`
         - `grouped[(category, obj.object_id)].append((layer_idx, fe, obj, rule_spec))`
6. **Resolve `grouped` with `truncated_by_key` support:**
   - First, handle `1 loaded entry`:
     - If `(category, obj_id)` is NOT in `truncated_by_key`: existing single-winner `winning_objects` behavior (`conflict_id=None`, `layer_count=1`).
     - If `(category, obj_id)` IS in `truncated_by_key`:
       - Build `timeline` from the loaded winner (`status="winner"`) and all `truncated_by_key[(category, obj_id)]` entries (`status="truncated"`), sorted by `(idx, fe.relpath, obj.start_line)`.
       - `identical = len({e.normalized_hash for e in timeline if e.normalized_hash is not None}) <= 1`
       - `trunc_count = len(truncated_by_key[(category, obj_id)])`
       - `reason = f"FIOS_TRUNCATE: '{posixpath.basename(winner_fe.display_path)}' ({winner_mod}) loaded uncontested; {trunc_count} earlier file definition(s) truncated before reaching this key."`
       - If `not identical`: append `" Dropped copy differs and was not loaded."`
       - Emit `ConflictRecord(..., tier="object", scope="duplicate_ok", rule="FIOS_TRUNCATE", category=category, key=obj_id, resolution_reason=reason, identical=identical, winner_layer=winner_idx, losing_layers=(), timeline=timeline)`.
       - Store `WinningObject(..., conflict_id=cid, layer_count=len(timeline))`.
   - For `>=2 loaded entries`:
     - Update the `elif effective_rule == "FIOS":` branch to `elif effective_rule in FIRST_WINS_RULES:` so `FIOS_TRUNCATE` never falls into `else: # UNKNOWN_DEFAULT`.
     - Compute `winner`, `scope`, `losing_layers`, and `identical` from **loaded entries only**.
     - If `(category, obj_id)` is in `truncations_by_trigger`: append `f"; truncates {n_files} later file(s) ({n_dropped} tail system(s) dropped)"` to `winner_reason`.
     - Merge `truncated_by_key.get((category, obj_id), ())` entries into `timeline` with `status="truncated"`, sorted by `(idx, fe.relpath, obj.start_line)`.
     - Set `WinningObject.layer_count = len(timeline)`.
7. **Finalize `truncated_files`:**
   - For each pending truncation record:
     - `lost_keys = tuple(k for k in p["dropped_keys"] if k not in loaded_keys)`
     - Construct `TruncatedFileRecord`.
   - Sort `truncated_files` by `(r.truncated_relpath.lower(), r.trigger_key)` and store on `WorldIndex`.

---

## Step 4: Validation & Baseline Audit
1. **`stellaris_codex/validate/rules.py`:**
   - Extend `make_finding_id`:
     ```python
     def make_finding_id(
         code: str,
         registry_ids: tuple[str, ...] | list[str],
         *,
         directed: bool = False,
         discriminator: str | None = None,
     ) -> str:
         payload = f"{code}:{'|'.join(registry_ids if directed else sorted(registry_ids))}"
         if discriminator is not None:
             payload = f"{payload}:{discriminator}"
         return hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16]
     ```
2. **`stellaris_codex/validate/baseline.py`:**
   - Export `TRUNCATION_ADVICE`:
     `"The game stops reading a file at the first system that an earlier file already defines, so a new file here can remove other systems. To restore lost systems without changing any winner, copy them into a file whose name sorts last (e.g. common/solar_system_initializers/~zz_restore.txt). To change which version wins, use full-file overrides under the original paths: put the version you want in the earliest file that defines the system, and remove that system from every later file."`
   - Export helper `count_distinct_lost_systems(truncated_files: Sequence[TruncatedFileRecord]) -> int`: returns `len({k for r in truncated_files for k in r.lost_keys})`.
   - Pass optional `discriminator: str | None = None` through `_add_finding` to `make_finding_id`.
   - Update `vanilla_wins_fios`:
     - Match `conflict.scope == "vanilla_wins" and conflict.rule in FIRST_WINS_RULES and not conflict.identical`.
     - Include only `entry.layer_index > 0 and entry.status == "overridden"` (never `"truncated"`).
     - Track `vanilla_fios_by_mod` (plain `FIOS`) and `vanilla_fios_truncate_by_mod` (`FIOS_TRUNCATE`) separately.
     - Plain `FIOS` emits with `discriminator=None`, existing `suggested_action`, existing `evidence_hash`.
     - `FIOS_TRUNCATE` emits with `discriminator="FIOS_TRUNCATE"`, `suggested_action=TRUNCATION_ADVICE`, `evidence_hash=make_evidence_hash("vanilla_wins_fios", reg_id, "FIOS_TRUNCATE", sorted(keys))`.
   - Add `solar_system_initializer_truncation` findings for each `rec` in `world_index.truncated_files` where `rec.lost_keys`:
     - `code="solar_system_initializer_truncation"`, `severity="warning"`, `category="conflicts"`, `discriminator=rec.truncated_relpath.lower()`
     - `title`: `f"Truncated solar system initializer file: {rec.truncated_relpath} ({rec.truncated_mod})"`
     - `detail`: names `rec.truncated_relpath` (`rec.truncated_mod`), `rec.trigger_key`, `rec.earlier_relpath` (`rec.earlier_mod`), and `len(rec.lost_keys)` + sample/list of lost system IDs (up to 10 with `...` suffix if longer).
     - `registry_ids`: deduplicated tuple of non-vanilla IDs from `(rec.truncated_registry_id, rec.earlier_registry_id)`.
     - `suggested_action=TRUNCATION_ADVICE`
     - `evidence_hash=make_evidence_hash("solar_system_initializer_truncation", rec.truncated_relpath.lower(), rec.trigger_key, sorted(rec.lost_keys))`.
3. **`stellaris_codex/validate/script_impact.py`:**
   - Import `FIRST_WINS_RULES` from `stellaris_codex.index.rules`.
   - Update `_select_strongest_loser` to check `rule in FIRST_WINS_RULES`.
   - Add `truncated_from_line: int | None = None` parameter to `_scan_file_references` (`:336-352`). When `truncated_from_line is not None`, filter `tokens = [t for t in tokens if t.line < truncated_from_line]` **before** computing `surviving_tokens` and running the main scanning loop, so dropped-tail lines produce neither producers nor references (`missing_reference`, `broken_reference`, `dropped_producer`, `overridden_dependency`).
   - Build `truncated_cutoffs: dict[tuple[int, str], int]` from `world_index.truncated_files` where `rec.truncated_layer > 0`, keyed by `(rec.truncated_layer, rec.truncated_relpath.replace("\\", "/").lstrip("/").lower())` (taking `min` if ever duplicated), and pass `truncated_cutoffs.get((cur_layer_idx, cur_norm))` to `_scan_file_references` (`:648`). Leave `overridden_line_ranges` untouched so ordinary overridden blocks keep existing behavior.
   - Verify line 822 still filters `e.status == "overridden"`.
4. **`stellaris_codex/validate/error_log.py`:**
   - Add `"FIOS_TRUNCATE"` to `_SINGLE_WINNER_RULES`.
5. **`stellaris_codex/validate/whatif.py`:**
   - Update `_serialize_conflict_summary` (`:84`): `"participant_count": sum(1 for e in conflict.timeline if e.status != "truncated")`.

---

## Step 5: API Router Timeline Filters
1. **`stellaris_codex/api/routers/conflicts.py`:**
   - `:92` (loser filter): skip `e.status in ("winner", "truncated")`.
   - `:138` (`_is_expected`): `losers = {e.layer_index for e in c.timeline if e.status != "truncated"} - {0, c.winner_layer}`.
2. **`stellaris_codex/api/routers/mod_records.py`:**
   - `:163-179`: skip `c.scope in ("additive_merge", "duplicate_ok")` and skip `e.status == "truncated"` when building `participants`.
3. **`stellaris_codex/api/routers/playsets.py`:**
   - `:974`: skip `e.status == "truncated"` in the timeline loop.
4. **`stellaris_codex/api/routers/catalog.py`:**
   - `:170-185`: include `"status": e.status` on each timeline entry (and `"status": "winner"` on the single-layer fallback).

---

## Step 6: Unit Tests & Verification
1. **`tests/test_resolver.py`:**
   - `00_a.txt` (`sys_1`) + `01_b.txt` (`sys_1`, `sys_2`, `sys_3`) + `02_c.txt` (`sys_3`): `sys_2` absent from `winning_objects`; `02_c.txt` wins `sys_3` (`scope="duplicate_ok"`, `losing_layers=()`, `layer_count=2`, `identical` computed across timeline hashes, `01_b.txt` status `"truncated"`); `TruncatedFileRecord` has `dropped_keys=("sys_2", "sys_3")`, `lost_keys=("sys_2",)`.
   - Later restoration file (`~zz_restore.txt` defining `sys_2`): `sys_2` loads from restoration file, `lost_keys == ()`.
   - Identical copies of `sys_1`: still truncates `01_b.txt` and drops `sys_2`.
   - Dropped-tail non-propagation: `01_b.txt`'s dropped `sys_3` does not truncate `02_c.txt`'s `sys_4`.
   - Intra-file duplicate in `00_a.txt` does not trigger truncation.
   - Truncating file sorting last (`zz_b.txt` vs `00_a.txt`): first-wins order still applies (not `UNKNOWN_DEFAULT`).
   - Mod file sorting before Vanilla truncates the layer-0 Vanilla file.
   - Restoration file that includes the trigger key is itself truncated.
   - Trigger key as the last object in a file: `dropped_keys == ()`.
   - Key dropped by two files and loaded by none: no `ConflictRecord`.
   - Differing dropped-tail copy whose key is loaded elsewhere: `scope="duplicate_ok"`, `resolution_reason` mentions differing dropped copy.
   - Top-level `inline_script` regression test: parser omits it from `fe.objects`, and synthetic `FileEntry` with `inline_script` does not trigger truncation.
   - Rule lookup test: `common/solar_system_initializers/00_test.txt` → `FIOS_TRUNCATE`.
   - Two-or-more loaded entries branch with truncated entries: timeline merge, `layer_count`, `identical`/`scope`/`losing_layers` computed from loaded entries only, and `"; truncates N later file(s)"` note in `resolution_reason`.
   - `object_count` still counts dropped tail objects.
2. **`tests/test_validate.py`:**
   - `solar_system_initializer_truncation` warning emitted when `lost_keys` non-empty (fields, advice, unique `finding_id` per file, deterministic `evidence_hash`).
   - Truncation finding whose truncated file is Vanilla (`layer 0`) and earlier file is a mod (`registry_ids` contains only the mod).
   - Silent when all dropped tail keys are restored (`lost_keys == ()`), even when a dropped copy differed.
   - Trigger key as last object (`dropped_keys == ()`): no finding.
   - `count_distinct_lost_systems` across multiple truncated files sharing a lost key.
   - `vanilla_wins_fios`: `FIOS_TRUNCATE` gets `TRUNCATION_ADVICE` and distinct `finding_id` alongside plain `FIOS`; `status="truncated"` excluded.
   - `make_finding_id` with `discriminator=None` preserves exact legacy hash.
   - `error_log.py` `_SINGLE_WINNER_RULES` contains `"FIOS_TRUNCATE"`.
3. **`tests/test_script_impact.py`:**
   - Dropped tail lines after `trigger_line` are skipped (no broken/missing reference findings from dead tail).
   - `status="truncated"` excluded from `overridden_dependency`.
4. **Router & What-If tests (`tests/test_api.py`, `tests/test_expected_conflicts.py`, `tests/test_mod_records_api.py`, `tests/test_catalog.py`):**
   - `whatif.py` `participant_count` excludes `status="truncated"`.
   - `conflicts.py` loser filter and `_is_expected` ignore `status="truncated"`.
   - `mod_records.py` pair win counts exclude `status="truncated"` and `duplicate_ok`.
   - `playsets.py` `_conflict_winner_and_participants` excludes `status="truncated"`.
   - `catalog.py` entity detail timeline includes `"status"`.
5. **Checks & Interim Patch Builder Note:**
   - Update `tests/test_patch_entry_routes.py:133` to use a plain `FIOS` folder (`common/scripted_variables`) for the `!00_codex_p.txt` filename-preservation case, and add one assertion that resolving a `common/solar_system_initializers` object conflict with auto-generated filename returns HTTP 400. (Interim Phase 1 behavior: auto-named object patches return generic `Unsupported folder rule 'FIOS_TRUNCATE'`, and custom-`target_filename` stays open until Phase 2 replaces both with the full folder/path/`LOAD_ORDER` guard and truncation-specific message.)
   - Run `ruff check stellaris_codex tests`.
   - Run `python -m pytest -q` (confirm `tests/test_stellaris_advisor_surface.py` passes).
   - Run `tools/agent/check_rules_vs_wiki.py` when a saved wiki HTML page is present (record as skipped if absent).
   - Real-playset arithmetic check (160/16/53 from 9 files; 169/16/0 with restoration patch) and live-engine probe are manual acceptance checks owned by Phase 3 alongside the final branch review.
