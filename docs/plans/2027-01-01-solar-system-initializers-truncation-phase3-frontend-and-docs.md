# Phase 3 Plan: Frontend `FIOS_TRUNCATE` UI, Static Rebuild & Documentation

**Spec:** `docs/specs/2027-01-01-solar-system-initializers-truncation-design.md`  
**Base commit:** `e338489` (end of Phase 2 on `feat/solar-system-initializers-truncation`)  
**Scope:** Web UI updates (`web/src/`), frontend unit tests, static bundle rebuild (`stellaris_codex/static/`), documentation (`CHANGELOG.md`, `README.md`, `ARCHITECTURE.md`), and verification.  
**Release coupling:** Phase 3 completes the UI/docs paired with Phases 1 and 2 in the same PR.

---

## Step 1: Shared Patch Rule Helpers & Types
1. **`web/src/utils/patchRules.ts`:**
   - Add `"FIOS_TRUNCATE"` to `NON_PATCHABLE_RULES`:
     ```ts
     export const NON_PATCHABLE_RULES: ReadonlySet<string> = new Set([
       "MERGE",
       "DUPL",
       "REPLACE_PATH",
       "FIOS_TRUNCATE",
     ]);
     ```
   - Export:
     - `TRUNCATION_FOLDERS: readonly string[] = ["common/solar_system_initializers"]`
     - `TRUNCATION_BLOCK_REASON` (matching backend `TRUNCATION_ADVICE` verbatim):
       `"The game stops reading a file at the first system that an earlier file already defines, so a new file here can remove other systems. To restore lost systems without changing any winner, copy them into a file whose name sorts last (e.g. common/solar_system_initializers/~zz_restore.txt). To change which version wins, use full-file overrides under the original paths: put the version you want in the earliest file that defines the system, and remove that system from every later file."`
     - `isTruncationFolder(categoryOrPath: string | null | undefined): boolean` (normalizes `\` → `/`, trims leading/trailing `/`, lowercases, checks equality or `startsWith(folder + "/")`).
     - `isTruncationPatchTarget(rule: string | null | undefined, category: string | null | undefined): boolean`: returns `(rule ?? "").trim().toUpperCase() === "FIOS_TRUNCATE" || isTruncationFolder(category)`.
     - `isNonPatchableObjectTarget(rule: string | null | undefined, category: string | null | undefined): boolean`: returns `NON_PATCHABLE_RULES.has((rule ?? "").trim().toUpperCase()) || isTruncationFolder(category)`.
2. **`web/src/api/types.ts`:**
   - Add `"truncated"` to `ProvenanceEntryDto["status"]` (`:226`).
   - Add optional `status?: ProvenanceEntryDto["status"];` to `CatalogTimelineEntry` (`:849-856`).

---

## Step 2: Conflict Table, Filter Bar & Diff Drawer
1. **`web/src/components/conflicts/ConflictRow.tsx`:**
   - In `rulePillClass` (`:40-57`), add:
     ```ts
     case "FIOS_TRUNCATE":
       return "border-rose-500/40 bg-rose-500/15 text-rose-300";
     ```
   - In `inspectLabel` (`:131-134`):
     ```ts
     const inspectLabel =
       !c.identical && !(c.tier === "object" && isNonPatchableObjectTarget(c.rule, c.category))
         ? "Inspect / Patch"
         : "Inspect Diff";
     ```
     (Import `isNonPatchableObjectTarget` from `../../utils/patchRules`; drop unused `NON_PATCHABLE_RULES` import if no longer used. Note: this aligns `inspectLabel` with `ConflictDiffDrawer.tsx:387-388`, which enables patching on file-tier `REPLACE_PATH` rows; update `ConflictTriage.test.tsx:871-873` accordingly.)
   - In `losers` (`:100-107`): filter `e.status !== "truncated" && c.losing_layers.includes(e.layer_index)` so a truncated entry sharing a losing layer is never counted twice.
2. **`web/src/components/conflicts/ConflictFilterBar.tsx`:**
   - Add `{ value: "FIOS_TRUNCATE", label: "FIOS_TRUNCATE (Truncating)" }` to `RULE_OPTIONS` (`:19-30`), right after `FIOS`.
3. **`stellaris_codex/api/routers/conflicts.py` (`_entry_by_layer`, `:37-44`):**
   - Prefer entries with `status != "truncated"` when multiple entries share a `layer_index` on a losing layer (keep `winner` highest priority).
4. **`web/src/components/ConflictDiffDrawer.tsx`:**
   - In `statusBadge` (`:178-200`), add:
     ```ts
     case "truncated":
       return {
         label: "truncated",
         cls: "border-rose-500/40 bg-rose-500/15 text-rose-300",
       };
     ```
   - Compute `isUnsupportedObjectRule` (`:387-388`):
     ```ts
     const isUnsupportedObjectRule =
       conflict.tier === "object" && isNonPatchableObjectTarget(conflict.rule, conflict.category);
     const isTruncationTarget =
       conflict.tier === "object" && isTruncationPatchTarget(conflict.rule, conflict.category);
     ```
   - When `isTruncationTarget` is true, use `TRUNCATION_BLOCK_REASON` in the tooltips and the amber/rose warning banner (`:664-734`) instead of the generic "duplicate execution" text.
   - Hide `"Set Left"` / `"Set Right"` buttons on a `truncated` timeline row whose `layer_index` is shared with another timeline entry (so the user never clicks Set Left/Right on a truncated row only to select the loaded copy).

---

## Step 3: Entity Inspector Drawer, Manual Merge Modal & Patch Builder View
1. **`web/src/components/EntityInspectorDrawer.tsx`:**
   - Compute:
     ```ts
     const isTruncationTarget = Boolean(
       detail && isTruncationPatchTarget(detail.rule, detail.category),
     );
     const nonPatchable = Boolean(
       detail && isNonPatchableObjectTarget(detail.rule, detail.category),
     );
     ```
   - Show `TRUNCATION_BLOCK_REASON` when `isTruncationTarget` is true (`:515-520`).
   - In the Layer Provenance timeline (`:371-405`): derive the badge from `entry.status` when present (`"winner"` → `"Winner"`, `"truncated"` → `"truncated"` with rose styling, otherwise `"Overridden"`), falling back to `entry.layer_index === detail.winner_layer` only when `entry.status` is omitted.
   - Header layer count badge (`:240-243`): compute distinct non-truncated layers from `detail.timeline` (`new Set(detail.timeline.filter((e) => e.status !== "truncated").map((e) => e.layer_index)).size`) when `detail.timeline.length > 0`, falling back to `detail.layer_count`.
2. **`web/src/components/ManualMergeModal.tsx`:**
   - Update `nonVanillaLayerCount` (`:240-243`) to also exclude `entry.status === "truncated"`.
3. **`web/src/views/PatchBuilderView.tsx`:**
   - Verify `NON_PATCHABLE_RULES` now covers `"FIOS_TRUNCATE"`, so `rule_changed` staleness on legacy object entries renders `"Folder no longer accepts object patches"` and hides **Re-save with current rule**.
   - In the custom-entry form (`:1100-1143`):
     - Compute the resolved path the same way `_resolve_entry_relpath` does: normalize `cat = customCategory.trim().replace(/\\/g, "/").replace(/^\/+|\/+$/g, "")` and `tgt = customTargetFilename.trim().replace(/\\/g, "/").replace(/^\/+/, "")`; `joinedPath = tgt ? (cat && !tgt.toLowerCase().startsWith(cat.toLowerCase() + "/") ? `${cat}/${tgt}` : tgt) : cat`.
     - When `customTier === "object"` and (`isTruncationFolder(customCategory)` or `isTruncationFolder(joinedPath)`): show `TRUNCATION_BLOCK_REASON` inline in an amber/rose notice box.
     - When `customTier === "file"` and `isTruncationFolder(customCategory)`: show an inline note reminding the user that `target_filename` must be a full relative path (for example `common/solar_system_initializers/~zz_restore.txt`).

---

## Step 4: Documentation
1. **`CHANGELOG.md` (under `## [Unreleased]`, creating a `### Changed` heading if absent):**
   - **Added:** `FIOS_TRUNCATE` rule and cross-file truncation resolver for `common/solar_system_initializers` (`TruncatedFileRecord`, `status="truncated"` timeline entries, `solar_system_initializer_truncation` Baseline Audit warnings only when lost systems remain, `FIOS_TRUNCATE` filter/badges/truncation-safe advice, `script_impact.py` dead-tail cutoff, and `tools/agent/check_rules_vs_wiki.py` allowance).
   - **Changed:**
     - Blocked object-level new-file patching for `common/solar_system_initializers` across Patch Builder, API routes, Smart Merge, and UI (including rejecting `rule="LOAD_ORDER"` on any `tier="object"` entry and checking resolved target paths on `POST`/`PUT`). Legacy object entries with a stored `target_filename` remain deployable and are flagged `rule_changed`; `tier="file"` full-file overrides (including new filenames such as `common/solar_system_initializers/~zz_...txt`) remain supported.
     - Conflicts in `common/solar_system_initializers` now use `FIOS_TRUNCATE` and `duplicate_ok` for uncontested truncated shares, so earlier conflict acceptances whose fingerprint changes may drop.
     - Split `vanilla_wins_fios` per mod into plain `FIOS` vs `FIOS_TRUNCATE` (with `discriminator="FIOS_TRUNCATE"` and truncation-safe advice); if a mod's previous `vanilla_wins_fios` losses included or consisted solely of `common/solar_system_initializers` entries, its existing ignore may resurface once because the evidence hash / finding ID changed.
     - Updated `whatif.py` `participant_count`, `conflicts.py`, `mod_records.py`, and `playsets.py` to exclude `status="truncated"` from loss/conflict/participant counts.
2. **`README.md`:**
   - `:39`: Add `FIOS_TRUNCATE` to the modelled rule list.
   - `:52`: Add `FIOS_TRUNCATE` (`common/solar_system_initializers` file truncation) alongside `MERGE`/`DUPL`/`REPLACE_PATH` in the Patch Builder object-level guard description.
   - `:53`: Add `FIOS_TRUNCATE` (`common/solar_system_initializers`) to the Smart Merge raw-editor fallback list.
   - `:71`: Mention `solar_system_initializer_truncation` warnings in the Baseline Health Audit description.
   - `:109`: Remove `common/solar_system_initializers/` from the plain `FIOS` bullet and add a bullet for **`FIOS_TRUNCATE` (First In, Truncates on Duplicate)** describing cross-file truncation and why full-file overrides or `~zz_` restoration files are required.
   - `:115`: Note that for `FIOS_TRUNCATE` (`common/solar_system_initializers/`), renaming a file earlier truncates later files instead of safely winning; use a full-file override or copy lost systems into a `~zz_` file instead.
3. **`ARCHITECTURE.md`:**
   - `:20`: Add `FIOS_TRUNCATE` to the Tier 2 rules list.

---

## Step 5: Tests & Build
1. Add/update tests:
   - Python:
     - `tests/test_api.py` (or `tests/test_expected_conflicts.py`): `_entry_by_layer` prefers `status != "truncated"` over a `truncated` entry on the same losing layer.
     - `tests/test_patch_materializer.py`: read `TRUNCATION_BLOCK_REASON` from `web/src/utils/patchRules.ts` and assert it equals `rules.TRUNCATION_ADVICE`.
   - Frontend (`web/src/__tests__/`):
     - `patchRules` helper tests (`isTruncationFolder`, `isTruncationPatchTarget`, `isNonPatchableObjectTarget`, `NON_PATCHABLE_RULES` has `FIOS_TRUNCATE`).
     - `ConflictTriage.test.tsx:871-873`: update file-tier `REPLACE_PATH` row assertion to `"Inspect / Patch"`, and test a `FIOS_TRUNCATE` object row renders the `FIOS_TRUNCATE` pill and `"Inspect Diff"`, plus winner L1 + overridden L2 + truncated L2 shows 1 loser and `"1 layer"`.
     - `ConflictFilterBar` includes `FIOS_TRUNCATE` option in `RULE_OPTIONS`.
     - `ConflictDiffDrawer` renders `"truncated"` status badge and `TRUNCATION_BLOCK_REASON` banner, disables **Take Left**, **Take Right**, and **Manual Merge**, does not call `resolveConflictToPatch`, opens with truncated layer as default Left, and hides Set Left/Right on a truncated row sharing a layer with a loaded entry.
     - `EntityInspectorDrawer` derives badge from `entry.status` (`"truncated"` over `"Winner"`, `"overridden"` over `"Winner"`), displays distinct non-truncated layer count, disables **Send to Patch** with `TRUNCATION_BLOCK_REASON`, and does not call `sendCatalogEntityToPatch`.
     - `PatchBuilderView` renders `"Folder no longer accepts object patches"` and hides **Re-save with current rule** for `rule_changed` with `live_rule="FIOS_TRUNCATE"`, shows `TRUNCATION_BLOCK_REASON` inline for `tier="object"` with `category="common"` + `target_filename="solar_system_initializers/!00_new.txt"`, and shows the inline full-relpath hint for `tier="file"` in `common/solar_system_initializers`.
2. Run **sequentially** (not in parallel with pytest):
   - `npm run lint --prefix web`
   - `npm test --prefix web`
   - `npm run build --prefix web` (and commit rebuilt `stellaris_codex/static/`!)
   - `ruff check stellaris_codex tests`
   - `python -m pytest tests/test_patch_materializer.py tests/test_expected_conflicts.py -q` (and full `python -m pytest -q` if backend files changed).
3. Run final sanity check:
   - `git status --short` (confirm `stellaris_codex/static/` is staged/committed cleanly)
   - Document in the final summary that the real-playset arithmetic check (`160/16/53 from 9 files` without restoration patch; `169/16/0` with it) and live game / `error.log` probe (including identical-copy duplicate behavior) are manual owner acceptance checks to run against a copy of the Stellaris user folder.
