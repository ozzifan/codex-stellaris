# Phase 2 Plan: Patch Builder Truncation Guards, Smart Merge & Staleness

**Spec:** `docs/specs/2027-01-01-solar-system-initializers-truncation-design.md`  
**Base commit:** `0aa24c4` (end of Phase 1 on `feat/solar-system-initializers-truncation`)  
**Scope:** Backend Patch Builder guards (`materializer.py`, `entry_builder.py`, `api/routers/patches.py`), Smart Merge eligibility (`smart_merge.py`), Staleness (`staleness.py`), and comprehensive unit/route tests.  
**Out of scope for Phase 2:** Web UI, static bundle rebuild, `CHANGELOG.md`, `README.md`, `ARCHITECTURE.md`, and real-playset/live-engine manual acceptance checks (→ Phase 3).  
**Release coupling:** Phase 2 must land in the **same PR** as Phase 3. Between Phase 2 and Phase 3 commits on this branch, the unchanged UI still offers actions that now return HTTP 400 (`Re-save with current rule` in `PatchBuilderView`, `Take Left`/`Take Right`/`Manual Merge` in `ConflictDiffDrawer`, and `Send to Patch` in `EntityInspectorDrawer`).

---

## Step 1: Single Advice Constant (`rules.py` / `baseline.py`) & `stellaris_codex/patch/materializer.py`
1. Define `TRUNCATION_ADVICE` once in `stellaris_codex/index/rules.py` (which has zero project imports, avoiding any circular import between `validate.baseline` and `patch.materializer`):
   ```python
   TRUNCATION_ADVICE = (
       "The game stops reading a file at the first system that an earlier file already defines, "
       "so a new file here can remove other systems. To restore lost systems without changing "
       "any winner, copy them into a file whose name sorts last "
       "(e.g. common/solar_system_initializers/~zz_restore.txt). To change which version wins, "
       "use full-file overrides under the original paths: put the version you want in the "
       "earliest file that defines the system, and remove that system from every later file."
   )
   ```
   - In `stellaris_codex/validate/baseline.py`: replace the local literal with `from stellaris_codex.index.rules import FIRST_WINS_RULES, TRUNCATION_ADVICE` (re-export preserved).
   - In `stellaris_codex/patch/materializer.py`: import `TRUNCATION_ADVICE as TRUNCATION_BLOCK_REASON` and `is_truncation_folder` from `stellaris_codex.index.rules`.
2. Add `"FIOS_TRUNCATE"` to `_BLOCKED_OBJECT_RULES`.
3. Update `reject_blocked_object_rule`:
   ```python
   def reject_blocked_object_rule(
       rule: str,
       category: str,
       *,
       resolved_relpath: str = "",
   ) -> None:
       """Raise when a folder's rule or path disallows object-level new-file patching."""
       rule_upper = rule.strip().upper()
       if (
           rule_upper == "FIOS_TRUNCATE"
           or is_truncation_folder(category)
           or (resolved_relpath and is_truncation_folder(resolved_relpath))
       ):
           raise FilenameSelectionError(
               status_code=400,
               reason=TRUNCATION_BLOCK_REASON,
           )
       if rule_upper == "LOAD_ORDER":
           raise FilenameSelectionError(
               status_code=400,
               reason="Rule 'LOAD_ORDER' is only valid for file-tier entries.",
           )
       if rule_upper in _BLOCKED_OBJECT_RULES:
           raise FilenameSelectionError(
               status_code=400,
               reason=(
                   f"Object-level new-file patching is not supported for {rule_upper} folders "
                   f"({category}): creating a new file causes duplicate execution / double-firing. "
                   "Use a Tier 1 full-file override instead."
               ),
           )
   ```
4. Update `choose_target_filename` (`:185-199`):
   - Check `rule_upper == "LOAD_ORDER"` **before** calling `reject_blocked_object_rule(rule, category)`:
     ```python
     rule_upper = rule.strip().upper()
     if rule_upper == "LOAD_ORDER":
         return _validate_safe_relpath(source_relpath)
     reject_blocked_object_rule(rule, category)
     ```
   - This keeps `tier="file"` (`LOAD_ORDER`) callers working while preventing `tier="object"` callers from bypassing `reject_blocked_object_rule` with `rule="LOAD_ORDER"`.
5. Leave `_resolve_entry_relpath` unchanged for legacy object entries **with a stored `target_filename`** so they remain deployable (while flagged `rule_changed` by staleness). For legacy object entries with an **empty** `target_filename`, catch `FilenameSelectionError` from `choose_target_filename` inside `_resolve_entry_relpath` and re-raise with `entry.entry_id` included in the reason and `blocking_relpath=entry.category` (remedy: delete the entry and re-add as a full-file override).

---

## Step 2: `stellaris_codex/patch/entry_builder.py`
1. In `build_patch_entry` (`:125-133`):
   - When `not is_file`:
     - Call `reject_blocked_object_rule(rule, conflict.category)` before choosing `target_filename`.
     - After constructing `entry`, compute `resolved = _resolve_entry_relpath(entry, slug)` and call `reject_blocked_object_rule(rule, conflict.category, resolved_relpath=resolved)` before returning `(entry, blob_bytes)`.
   - When `is_file` (`whole_file=True` or `conflict.tier == "file"`), `rule == "LOAD_ORDER"` and no object-tier block runs.

---

## Step 3: `stellaris_codex/api/routers/patches.py`
1. **`POST /api/patches/{slug}/entries` (`create_patch_entry`, `:237-285`):**
   - When `req.tier == "file"`:
     - `rule = "LOAD_ORDER"`
     - Skip `reject_blocked_object_rule` completely.
     - Use `req.target_filename` if provided (full relpath such as `common/solar_system_initializers/~zz_codex_compat-lost-systems_1.txt`), else `choose_target_filename(rule, category, valid, [], source_relpath=req.source_relpath)`.
   - When `req.tier == "object"`:
     - Always call `reject_blocked_object_rule(rule, category)` **before** filename selection (blocks `FIOS_TRUNCATE`, `common/solar_system_initializers`, `LOAD_ORDER`, `MERGE`, `DUPL`, `REPLACE_PATH` even when `req.rule` is `"LIOS"` or `"FIOS"` and whether or not `req.target_filename` is set).
     - After constructing `entry`, compute `resolved = _resolve_entry_relpath(entry, valid)` and call `reject_blocked_object_rule(rule, category, resolved_relpath=resolved)` so `category="common"` + `target_filename="solar_system_initializers/!00_new.txt"` is rejected with HTTP 400.
2. **`PUT /api/patches/{slug}/entries/{entry_id}` (`update_patch_entry`, `:288-347`):**
   - When `existing.tier == "object"`:
     - Before mutating `existing`, compute `previous_relpath`:
       ```python
       previous_relpath = (
           _resolve_entry_relpath(existing, valid)
           if existing.target_filename.strip()
           else None
       )
       ```
     - If `req.rule is not None`:
       - Replace the hardcoded `if new_rule in {"MERGE", "DUPL", "REPLACE_PATH"}:` block with `reject_blocked_object_rule(req.rule, existing.category)`.
       - Set `existing.rule = req.rule.strip().upper()`.
       - Recompute `existing.target_filename` when `req.target_filename is None` (existing logic).
     - Apply `req.content` / `req.target_filename` / `req.local_vars` updates as before.
     - If `req.rule is not None`: compute `resolved = _resolve_entry_relpath(existing, valid)` and call `reject_blocked_object_rule(existing.rule, existing.category, resolved_relpath=resolved)`.
     - Else if `req.target_filename is not None`: compute `resolved = _resolve_entry_relpath(existing, valid)` and only if `resolved != previous_relpath`, call `reject_blocked_object_rule(existing.rule, existing.category, resolved_relpath=resolved)`.
       *(Allows content-only `PUT` saves from `PatchBuilderView.tsx:609-612`, which always sends `target_filename` even when unchanged, on legacy entries in `common/solar_system_initializers`, while blocking any `PUT` that moves an object entry into `common/solar_system_initializers/`.)*
   - When `existing.tier == "file"`: leave `target_filename` / `content` updates unrestricted (existing `req.rule is not None` HTTP 400 stays).

---

## Step 4: `stellaris_codex/patch/smart_merge.py`
1. Import `is_truncation_folder` from `stellaris_codex.index.rules` and `TRUNCATION_BLOCK_REASON` from `stellaris_codex.patch.materializer`.
2. In `_check_eligibility` (`:393-406`), called by `build_merge_preview` (`:630`):
   - Check truncation **before** `_BLOCKED_RULES`:
     ```python
     norm_rule = rule.strip().upper()
     if norm_rule == "FIOS_TRUNCATE" or is_truncation_folder(category):
         return TRUNCATION_BLOCK_REASON
     if norm_rule in _BLOCKED_RULES:
         return f"Rule '{norm_rule}' is not eligible for Smart Merge."
     ```
   - Do **not** add `"FIOS_TRUNCATE"` to `_BLOCKED_RULES` (avoids returning the generic rule-not-eligible message).

---

## Step 5: `stellaris_codex/patch/staleness.py`
1. Add `"FIOS_TRUNCATE"` to `_BLOCKED` (`:39`):
   ```python
   _BLOCKED = frozenset({"MERGE", "DUPL", "REPLACE_PATH", "FIOS_TRUNCATE"})
   ```
2. Verify `precedence_class("FIOS_TRUNCATE") == "blocked"`.
3. Verify `check_entry_staleness` (`:272-282`):
   - Legacy `tier="object"` entries in `common/solar_system_initializers` stored with `rule="FIOS"` (`"first"`) vs live `FIOS_TRUNCATE` (`"blocked"`) return `EntryStaleness(status="rule_changed", ..., live_rule="FIOS_TRUNCATE")`.
   - `tier="file"` entries in `common/solar_system_initializers` (including new filenames like `common/solar_system_initializers/~zz_codex_compat-lost-systems_1.txt`) skip the `entry.tier == "object"` rule check and never get `rule_changed`.

---

## Step 6: Unit & Route Tests
1. **`tests/test_patch_materializer.py`:**
   - `reject_blocked_object_rule` raises `FilenameSelectionError(400)` with `TRUNCATION_BLOCK_REASON` for:
     - `rule="FIOS_TRUNCATE"`
     - `category="common/solar_system_initializers"` with `rule="LIOS"` or `rule="FIOS"`
     - `category="common"` with `resolved_relpath="common/solar_system_initializers/!00_new.txt"`
   - `reject_blocked_object_rule` raises `FilenameSelectionError(400)` with `"Rule 'LOAD_ORDER' is only valid for file-tier entries."` for `rule="LOAD_ORDER"` on a non-truncation folder.
   - `choose_target_filename("LOAD_ORDER", "common/solar_system_initializers", "p", [], source_relpath="common/solar_system_initializers/~zz_restore.txt")` succeeds (file-tier path preserved).
   - `materialize_patch_tree` with a `tier="file"` entry having `target_filename="common/solar_system_initializers/~zz_codex_compat-lost-systems_1.txt"` writes the file at **that exact path under `mod_tree/`**.
   - `materialize_patch_tree` with a legacy `tier="object"` entry that has a stored `target_filename` still materializes without raising.
2. **`tests/test_patch_entry_routes.py`:**
   - Update `test_resolve_solar_system_initializer_object_auto_filename_returns_400` (added in Phase 1) to assert `TRUNCATION_BLOCK_REASON` appears in the HTTP 400 detail.
   - `POST /api/patches/{slug}/entries` with `tier="object"` refuses (HTTP 400):
     - `category="common/solar_system_initializers"`, `rule="LIOS"`
     - `category="common/solar_system_initializers"`, `rule="FIOS"`
     - `category="common/solar_system_initializers"`, `rule="LOAD_ORDER"`
     - `category="common/buildings"`, `rule="LOAD_ORDER"`
     - `category="common"`, `rule="LIOS"`, `target_filename="solar_system_initializers/!00_new.txt"`
   - `PUT /api/patches/{slug}/entries/{entry_id}` on an existing `tier="object"` entry refuses (HTTP 400):
     - updating `rule="LOAD_ORDER"` or `rule="FIOS_TRUNCATE"`
     - updating `rule="LIOS"` or `rule="FIOS"` on a legacy `common/solar_system_initializers` object entry
     - updating only `target_filename` to move a `category="common"` object entry into `solar_system_initializers/!00_new.txt`
   - Content-only `PUT` on a legacy `tier="object"` entry in `common/solar_system_initializers` (sending its **unchanged** `target_filename` alongside new `content`) succeeds with HTTP 200.
   - `POST /api/patches/{slug}/resolve-conflict` with `tier_override="file"` for a `common/solar_system_initializers` conflict returns HTTP 200 and writes the file at its original relpath.
   - `POST /api/catalog/send-to-patch` for a `common/solar_system_initializers` object returns HTTP 400 with `TRUNCATION_BLOCK_REASON`.
   - `tier="file"` entry in `common/solar_system_initializers` with `target_filename="common/solar_system_initializers/~zz_codex_compat-lost-systems_1.txt"`: `POST` saves, `deploy` succeeds, and the file lands at `mod_tree/common/solar_system_initializers/~zz_codex_compat-lost-systems_1.txt`.
3. **`tests/test_smart_merge.py`:**
   - `build_merge_preview` with `category="common/solar_system_initializers"` (even with `rule="FIOS"`) and with `rule="FIOS_TRUNCATE"` both return `supported=False` and `reason == TRUNCATION_BLOCK_REASON`.
4. **`tests/test_patch_staleness.py`:**
   - Legacy `tier="object"` entry (`rule="FIOS"`, `category="common/solar_system_initializers"`) returns `status="rule_changed"`, `live_rule="FIOS_TRUNCATE"`.
   - `tier="file"` entry (`rule="LOAD_ORDER"`, `target_filename="common/solar_system_initializers/~zz_codex_compat-lost-systems_1.txt"`) does **not** get `rule_changed` (returns `None` when source tracked, or `"unknown"` when untracked — never `"rule_changed"`).
5. **Checks:**
   - `ruff check stellaris_codex tests`
   - `python -m pytest -q`
