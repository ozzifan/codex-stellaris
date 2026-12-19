# Plan Review Notes — Side-by-Side Playset Compare & Staging Merge Builder

**Reviewed Spec:** `docs/specs/2026-12-19-side-by-side-playset-compare-builder-design.md`
**Date:** 2026-12-19

This file records the pre-implementation spec/plan review findings and how each was resolved in the design specification and implementation plan (per `docs/review-process.md`).

## Findings & Resolutions

### P2 (Should Fix Before Implementation)

- **`P2-1` — Strict shared item type validation across `POST /api/playsets` and `PUT /api/playsets/{slug}`:**
  - *Finding:* `_item_from_dict` (`stellaris_codex/playsets/store.py`) previously accepted arbitrary value types (`list`, `dict`, `int`) for `registry_id`, `id`, `title`, and `color`, and fell back to `"mod"` on unknown `type` values; saving a non-string `registry_id` caused `resolve_active()` and subsequent app startups to fail with `TypeError: unhashable type`.
  - *Resolution:* Added shared `parse_and_validate_playset_items` in `playsets/store.py` enforced by both `POST /api/playsets` and `PUT /api/playsets/{slug}` before any disk write, rejecting non-dict items, unknown `type`s, non-string/blank/duplicate mod `registry_id`s, non-bool `enabled`/`collapsed`, and non-string separator metadata with `HTTP 400`.
- **`P2-2` — Smart default Left source playset:**
  - *Finding:* Picking the first non-active playset in list order selected `4-6-2-new-game` (`0` items), opening the staging builder with an empty Left pane.
  - *Resolution:* Added `pickSmartDefaultLeftSlug` to select the most recently updated non-active playset with `mod_count > 0` (falling back gracefully when all other playsets are empty).
- **`P2-3` — Separate `stageDelta` (Staged vs. Right Baseline) from `leftVsStage` (Left vs. Staged):**
  - *Finding:* Defining the footer change counter as `Left vs. Staged Right` reported `+0 ~95 -0` before any edit and did not change when removing/toggling Right-only mods.
  - *Resolution:* Split `computeStageComparison` into `stageDelta` (`baseRightItems` vs. `stagedRightItems`, powering Right badges, `Changed` filter, `isDirty`, and the footer summary) and `leftVsStage` (`leftItems` vs. `stagedRightItems`, powering Left pills and `Diff Summary`).
- **`P2-4` — Meaningful non-drag destinations for `Stage Missing →`, `+ Stage`, and `Align →`:**
  - *Finding:* Bulk-inserting a selection containing already-shared mods dumped shared mods to the tail, and moving already-ordered rows had no useful target.
  - *Resolution:* Restricted toolbar `Stage Missing (M) →` to `Only in Left` selected mods, hid move buttons on `In Right` rows whose relative order already matches, placed `+ Stage` into the pinned section (or next to its preceding shared Left neighbor / tail before Codex patches), and anchored `Align →` on LIS-ordered shared neighbors.
- **`P2-5` — Uninstalled / missing-descriptor mods on Left:**
  - *Finding:* Playsets containing Workshop IDs without a local `.mod` descriptor (`!modsById.has(registry_id)`) could be bulk-staged silently into the new playset.
  - *Resolution:* Badged missing-descriptor mods `Not Installed`, excluded them from `Select Visible` and `Select Section` bulk selectors, and added an amber `not installed` counter in the footer when manually staged.

### P3 (Minor & Contract Polish)

- **`P3-1`:** Disabled `Create & Load Playset` when `totalMods === 0` or (`!isDirty && !rightSnapshot`), and rejected `activate=True` with zero mod items (`HTTP 400`).
- **`P3-2`:** Used Longest Increasing Subsequence (LIS) relative ordering for Left's `Order Differs` filter (avoiding mass rank-shift noise when mods are inserted near the top) while keeping classic 1-based rank moves in `Diff Summary`.
- **`P3-3`:** Widened modal panel cap from `max-w-7xl` (`1280px`) to `w-[95vw] max-w-[1760px]`.
- **`P3-4`:** Standardized Codex patch detection on `/^(?:mod\/)?codex_patch_/i` and tested `findDefaultTailInsertIndex` across trailing patches and patch-heading separators.
- **`P3-5`:** Wrapped `copy_triage` in `try ... except OSError` returning non-fatal `triage_warning` so post-save sidecar I/O errors do not leave unactivated duplicate playsets on retry (and surfaced `triage_warning` in both Compare and top-bar Clone toasts).
- **`P3-6`:** Added busy spinner, minute-scale indexing notice for large playsets, `inert` pane lock, and `closeDisabled={creating}` while `POST /api/playsets` resolves `WorldIndex`.
- **`P3-7`:** Stripped and deduplicated separator `id`s in both `parse_and_validate_playset_items` and `sanitizeStageItems`, regenerating blank or duplicate IDs without collision.
- **`P3-8`:** Populated all 8 nullable `PlaysetItemDto` fields via `makeModItemDto` / `makeSeparatorItemDto`.
- **`P3-9`:** Preserved `GET /api/playsets/compare` and `api.comparePlaysets` intact, updated `Views.test.tsx`, and added dedicated backend and frontend test suites (`test_api.py`, `playsetStaging.test.ts`, `PlaysetCompareModal.test.tsx`).
- **`P3-10`:** Carried over Left's `enabled` state and `note` when staging `Only in Left` mods while preserving Right's `enabled` state and `note` when repositioning already-present mods.
