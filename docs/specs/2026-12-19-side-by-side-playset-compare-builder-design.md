# Side-by-Side Playset Compare & Staging Merge Builder — Design Specification

**Date:** 2026-12-19
**Status:** Approved
**Parent Project:** Codex: Stellaris

---

## 1. Intent & Why

Comparing two large Stellaris playsets—such as an imported Steam Workshop collection on the Left against a user's curated playset on the Right—currently shows only a single-column, read-only delta list (`Moved`, `Added`, `Removed`, `Toggled`). While that reports *what* differs, it gives no surrounding load-order context and no way to act on the comparison: cherry-picking 15 missing mods from a reference collection into the right load-order slot requires memorizing mod names, closing the modal, adding them one by one, and dragging them across 150+ rows.

This specification upgrades **Compare Playsets & Snapshots** (`PlaysetCompareModal.tsx`) into a **Side-by-Side Playset Staging Builder** (while keeping a 1-click toggle to the classic **Diff Summary** view):
1. **Left Pane (Read-Only Source)** displays the full ordered mod and separator list of any playset or snapshot, with search, diff-status filters (`All`, `Only in Left`, `Moved`, `Same`), multi-select (`Checkbox`, `Ctrl/Cmd+Click`, `Shift+Click`, `Select Visible`, `Select Section`), and drag-and-drop (plus keyboard/button insertion).
2. **Right Pane (Editable Staged Target)** seeds from the target playset or snapshot (preserving its MO2-style section separators), accepts single or multi-mod drops at an exact before/after row line or into a section separator—inserting missing mods and repositioning already-present mods without ever creating duplicates—and supports direct in-pane reordering, enable/disable toggling, removal, and in-memory Undo/Reset.
3. **Create & Load New Playset** atomically saves the staged result as a **new playset** (inheriting the Right playset's conflict-acceptance and validation-ignore triage sidecar), activates and indexes it in one backend pass, and returns the user straight to `LoadOrderView` on the new playset without mutating either original playset.

---

## 2. Goals, Non-Goals & Anti-Goals

### Goals
- **Two-pane side-by-side workspace (`95vw × 90vh`, `max-w-[1760px]`) with mode toggle:** Default to **Side-by-Side Builder** mode with an instant header segmented switch to **Diff Summary** (`Moved / Added / Removed / Toggled`, computed live for `Left → Staged Right`).
- **Multi-select & order-preserving cross-pane drag-and-drop:**
  - Select one or many mods on the Left via row checkboxes, `Ctrl/Cmd+Click`, `Shift+Click` range selection across visible installed rows, **Select Visible (N)**, or **Select Section** on a Left separator header (`Not Installed` mods without a local `.mod` descriptor are badged and excluded from `Shift+Click`, `Select Visible`, and `Select Section` bulk selectors so uninstalled Workshop ghosts are never pulled in by accident).
  - Dragging any selected Left mod drags the entire Left selection **in Left's top-to-bottom load-order sequence** (preserving relative load order regardless of click order); dragging an unselected Left mod drags that single mod. Once mods are placed (via drag-and-drop, `Stage Missing →`, `+ Stage`, `Align →`, or `Diff Summary`), the placed mods are cleared from Left and Right selections (`Stage Missing →` clears the entire Left selection) so subsequent drags never move earlier placements.
  - Dropping between rows (`before` top half / `after` bottom half of any Right row, even while Right is search-filtered!) resolves against the true index in `stagedRightItems`; dropping onto a Right **Section Separator** appends to the bottom of that section while staying before any trailing `codex_patch_*` block inside that section.
  - Keyboard and no-drag actions with meaningful destinations:
    - Left toolbar **`Stage Missing (K) →`** bulk-inserts only the **Left-only** mods in the current selection (placing regular mods into a pinned Right target section or before trailing Codex patches, and always routing any `codex_patch_*` mods in the selection to the tail) so `Select Visible` under `All` never dumps already-shared mods to the tail or interleaves patches mid-list.
    - Per-row Left actions: `Only in Left` rows show **`+ Stage`** (always at `{ kind: "end" }` when the mod matches `^(?:mod\/)?codex_patch_`, even if a section is pinned; otherwise into the pinned Right section if set, or immediately after the nearest preceding non-patch shared Left neighbor in `stagedRightItems` clamped before trailing Codex patches, falling back to `{ kind: "end" }`); shared rows whose **relative order** differs show **`Align →`** (anchoring strictly on **in-order pre-existing LIS members**—immediately `after` the nearest preceding LIS member, or `before` the nearest following LIS member if none precedes it—so every click strictly reduces `Order Differs` by at least 1); shared rows already in matching relative order show no redundant move button.
- **Duplicate-free staging & live Right-pane editing:**
  - Missing mods enter `stagedRightItems` preserving Left's `enabled` state (`enabled: leftItem.enabled`) and `note` with a `+ Added` badge (and flip to `Added → #K` on the Left so users immediately see what has already been pulled over).
  - Mods already present in `stagedRightItems` are **repositioned** on drop/align (preserving their existing Right `enabled` flag and `note`) with a `Moved (was #N)` badge—never creating duplicate `registry_id` entries.
  - Right pane also supports single/multi-row internal drag-reordering, inline `enabled` toggling, row removal (`×` on mods or separators), a target-section pin on separators, a `Changed` filter, and a 30-deep in-memory **Undo** (`Ctrl+Z` when outside text inputs + button) and **Reset** action.
  - Switching the **Left** source playset/snapshot preserves `stagedRightItems` so a user can cherry-pick mods from *multiple* reference playsets into one staged build before saving.
- **Shared strict item validation & atomic backend `POST /api/playsets`:**
  - Introduce one strict item parser/validator `parse_and_validate_playset_items` in `stellaris_codex/playsets/store.py` shared by **both** `POST /api/playsets` and `PUT /api/playsets/{slug}`: rejects non-dict items, unknown `type` values (only `"mod"` and `"separator"` allowed), non-string or blank mod `registry_id`s, non-boolean `enabled`/`collapsed`, non-string optional `note`/`id`/`title`/`color`, and duplicate mod `registry_id`s with `HTTP 400` *before* writing to disk; auto-generates unique `sep-<hex>` IDs for missing, blank, or duplicate separator `id`s.
  - Extend `CreatePlaysetRequest` (`POST /api/playsets`) with optional `items: list[dict[str, Any]] | None = None` and `activate: bool = False`. Under `state._lock`, validate `clone_from` and `items` (also rejecting zero-mod `items` when `activate=True` with `HTTP 400` so an empty staged playset cannot be accidentally activated), save once with `create_auto_snapshot=False`, copy `clone_from`'s `.triage/<src_slug>.json` sidecar with `OSError` resilience (recording a non-fatal `triage_warning` rather than returning `500` after saving `<slug>.json`), and when `activate=True` (or `state.active_slug is None`), set `active_slug` and run `state.resolve_active()` once.
- **Unsaved-edits guard:** Prompt `window.confirm("Discard unsaved staged playset changes?")` before closing the modal, swapping sides, or changing the Right baseline playset/snapshot selector whenever `stagedRightItems` differs from the loaded Right baseline.

### Non-Goals
- Mutating either the Left or Right playset in place from the Compare modal—output always creates and activates a **new** playset so original playsets remain untouched baselines.
- Running full VFS/Clausewitz conflict resolution on every drag inside the modal—staging edits are instant in-memory operations; `WorldIndex` resolves once under `state._lock` when **Create & Load Playset** is clicked (~1–45s depending on playset size and uncached manifests, during which the modal displays a busy notice, disables pane mutations with `inert`, and disables close).
- Mutating Paradox Launcher files (`dlc_load.json` / `launcher-v2.sqlite`) during Compare save—users review the newly loaded playset in Codex and click **Apply to Paradox** when ready.

### Anti-Goals & Hard Constraints
- **Never emit duplicate or malformed `registry_id` mod rows:** Both the frontend staging reducer (including initial hydration of legacy playsets/snapshots) and backend `POST /api/playsets` + `PUT /api/playsets/{slug}` must enforce strict string types and unique `registry_id`s per playset.
- **Never orphan partial files on validation failure:** `POST /api/playsets` and `PUT /api/playsets/{slug}` must validate `clone_from` existence and `items` types/uniqueness *before* writing `playsets/<slug>.json` or copying `.triage/<slug>.json`.
- **Keep local Codex patches (`^(?:mod\/)?codex_patch_` case-insensitive) safe on default appends:** Unanchored **`Stage Missing →`** / end-of-list drops insert immediately *before* any trailing Codex patch suffix (including any trailing separator that contains only Codex patches, or trailing separators after Codex patches) unless the user explicitly drops *after* a specific `codex_patch_*` row.
- **Preserve REST API compatibility:** Keep `GET /api/playsets/compare` and `api.comparePlaysets` intact for external/CLI callers.
- **Maintain modular component sizes:** Decompose staging logic and panes under `web/src/utils/playsetStaging.ts` and `web/src/components/compare/` (`CompareSourcePane.tsx`, `CompareTargetPane.tsx`, `CompareDiffSummary.tsx`) rather than growing `PlaysetCompareModal.tsx` into a monolith.

---

## 3. Approaches Considered

1. **Approach A — Wide Near-Full-Screen Modal (`95vw × 90vh`, `max-w-[1760px]`) + Atomic `POST /api/playsets` Create-and-Activate *(Selected)*:**
   - *How it works:* Expands `PlaysetCompareModal` into a wide two-pane staging workspace with a header toggle between **Side-by-Side Builder** and live **Diff Summary**, instant client-side staging reducer + undo stack, and an extended `POST /api/playsets` (`name`, `clone_from`, `items`, `activate: true`) that creates the playset, inherits Right's triage sidecar, and activates/resolves `WorldIndex` in one atomic backend call.
   - *Trade-off:* ~45 lines of backend validation + extension in `store.py`, `playsets.py`, and `schemas.py`, in exchange for zero double-indexing, zero orphaned playsets on error, and seamless launch from both `LoadOrderView` and `PlaysetHistoryModal`.
2. **Approach B — Dedicated 6th Top-Level Navigation Tab (or Pop-Out Route):**
   - *Trade-off:* Full-page persistence across tab switches, but crowds the 5-tab top navigation bar and complicates launching snapshot comparisons from `PlaysetHistoryModal`. Rejected.
3. **Approach C — Frontend-Only Modal Chaining `createPlayset` → `updatePlayset` → `activatePlayset`:**
   - *Trade-off:* Zero Python diff, but writes `playsets/<slug>.json` twice, cuts a redundant initial Undo snapshot of the pre-edit clone, and leaves a half-created playset if `updatePlayset` fails. Rejected.

---

## 4. Detailed Design

### 4.1 Backend Extension: Shared Strict Item Validation & Atomic `POST /api/playsets`

#### `parse_and_validate_playset_items(raw_items: Sequence[Any]) -> list[PlaysetItem]` (`stellaris_codex/playsets/store.py`)
Shared by **both** `POST /api/playsets` (when `req.items is not None`) and `PUT /api/playsets/{slug}` (when `req.items is not None`), converting `ValueError` to `HTTP 400` *before* writing to disk:
1. Verify every element `raw` is a `dict`.
2. Require `raw.get("type", "mod")` (when `"type"` is omitted or `None`, default `"mod"`) to be strictly `"mod"` or `"separator"`; reject any other string or non-string `type`.
3. For `"mod"` items:
   - Require `registry_id` to be `isinstance(reg, str)` with `reg.strip() != ""`; normalize to `reg.strip()`.
   - Require `enabled` (default `True`) to be `isinstance(..., bool)`.
   - Require `note` (default `""`) to be `str | None` (normalized to `""` when `None`).
4. For `"separator"` items:
   - Require `id`, `title`, and `color` (when present and not `None`) to be `isinstance(..., str)`.
   - Require `collapsed` (default `False`) to be `isinstance(..., bool)`.
   - Track `seen_sep_ids: set[str]`; if `id` is missing, blank, or already in `seen_sep_ids`, assign a fresh unique `f"sep-{uuid4().hex[:8]}"`.
5. Reject duplicate mod `registry_id`s via `dups = find_duplicate_mod_registry_ids(items)` (`ValueError(f"Duplicate mod registry_id in playset: {dups[0]}")`).

#### `CreatePlaysetRequest` (`stellaris_codex/api/schemas.py`)
```python
class CreatePlaysetRequest(BaseModel):
    name: str
    slug: str | None = None
    clone_from: str | None = None
    items: list[dict[str, Any]] | None = None
    activate: bool = False
```

#### `create_playset` (`stellaris_codex/api/routers/playsets.py`)
Under `with state._lock:`:
1. Compute `slug = state._unique_slug(req.name, req.slug)`; raise `HTTP 409` if `(state.playsets_dir / f"{slug}.json").is_file()`.
2. If `req.clone_from is not None`:
   - Validate `src_slug = _validate_slug_or_400(req.clone_from)` and load `src_ps = state.store.get_playset(src_slug)` (`HTTP 404` if missing).
3. Determine `items` and `source`:
   - If `req.items is not None`:
     - Parse & validate `items = parse_and_validate_playset_items(req.items)` (`ValueError` → `HTTP 400`).
     - `source = f"merge:{src_slug}"` if `src_slug is not None` else `"manual"`.
   - Else if `src_slug is not None`:
     - `items = [PlaysetItem(**asdict(i)) for i in src_ps.items]`
     - `source = f"clone:{src_slug}"`
   - Else:
     - `items = []`, `source = "manual"`.
   - If `req.activate` and `not any(i.type == "mod" for i in items)`: raise `HTTP 400 "Cannot activate a playset with zero mods."` across all three branches.
4. Save `ps = Playset(slug=slug, name=req.name.strip() or slug, source=source, updated_at=_utc_now_iso(), items=items)` via `state.store.save_playset(ps, create_auto_snapshot=False)`.
5. `triage_warning: str | None = None`: if `src_slug is not None`, call `state.triage_store.copy_triage(src_slug, ps.slug)` inside `try ... except OSError as exc:`—capturing `triage_warning = f"Could not copy triage sidecar from '{src_slug}': {exc}"` instead of failing with `HTTP 500` after saving `<slug>.json`.
6. If `req.activate or state.active_slug is None`:
   - `state._save_active_slug(ps.slug)`
   - Run `state.resolve_active()` synchronously under re-entrant `state._lock` (~1–45s depending on playset size and uncached manifests); if `resolve_active()` raises, delete the newly written `<slug>.json` and `.triage/<slug>.json` and restore `prev_active_slug` so retries never accumulate orphaned playsets.
7. Build response `resp = {**asdict(ps), "activated": state.active_slug == ps.slug}` (plus `"triage_warning": triage_warning` when non-null) and return `resp`.

---

### 4.2 Pure Staging & Live-Diff Engine (`web/src/utils/playsetStaging.ts`)

1. **Typed Item Factories & Hydration (`makeModItemDto`, `makeSeparatorItemDto`, `sanitizeStageItems`):**
   - `makeModItemDto(registryId, enabled = true, note = "")` and `makeSeparatorItemDto(title, id, color = null, collapsed = false)` populate all 8 `PlaysetItemDto` fields (`id: null, title: null, collapsed: false, color: null` for mods; `registry_id: null, enabled: true, note: ""` for separators).
   - `sanitizeStageItems(items: PlaysetItemDto[]): PlaysetItemDto[]` clones items, ensures unique non-empty separator `id`s (regenerating blank or duplicate separator IDs), and deduplicates `type === "mod"` items on first occurrence of `registry_id`.
2. **Two Distinct Deltas (`computeStageComparison(leftItems, baseRightItems, stagedRightItems, modsById)`):**
   - **A. `stageDelta` (`baseRightItems` vs. `stagedRightItems` — "What am I changing from Right baseline?"):**
     - Powers the **Right-pane row badges** (`+ Added`, `Moved (was #N)`, `Toggled`), the **Right `Changed` filter**, `isDirty`, `notInstalledStagedCount` (`!modsById.has(regId)`), and the **Footer summary counter** (`+added`, `~moved`, `!toggled`, `-removed`). Before any edit, `stageDelta` reports zero changes (`isDirty === false`).
   - **B. `leftVsStage` (`leftItems` vs. `stagedRightItems` — "How does Left compare against Staged Right?"):**
     - **Left row statuses (`LeftModStatus`):**
       - `"only_left"` — absent from `stagedRightItems`
       - `"added_to_stage"` — present in `stagedRightItems` at `#stagedPos`, absent from `baseRightItems`
       - `"in_both_reordered"` — pre-existing shared mod (`Left ∩ BaseRight ∩ StagedRight`) whose **relative order** among pre-existing shared mods differs between `leftItems` and `stagedRightItems` (computed via Longest Increasing Subsequence over `stagedPos` of pre-existing shared mods in Left order, so inserting 3 mods at the top of 114 shared mods—or appending missing mods at the tail—does **not** falsely flag untouched pre-existing mods as reordered!)
       - `"in_both_same"` — shared mod in matching relative order (also carries `leftEnabled !== stagedEnabled` indicator if toggled)
     - **Live `PlaysetDiffResponse` (`diffSummary`):** Uses classic 1-based mod rank (`_mod_positions` parity with `stellaris_codex/playsets/diff.py`) between `leftItems` and `stagedRightItems` exclusively for the **Diff Summary** mode (`Moved`, `Added`, `Removed`, `Toggled`, `unchanged_count`).
3. **Order-Preserving Insertion, Neighbor Alignment & Trailing-Patch Anchor (`insertOrMoveModsIntoStage`, `alignSharedModToLeftNeighbor`, `stageSingleLeftMod`):**
   - `CODEX_PATCH_ID_RE = /^(?:mod\/)?codex_patch_/i` (matching `LoadOrderView.tsx` and `routers/playsets.py`).
   - **Trailing-patch anchor (`findDefaultTailInsertIndex(stagedItems)`):** Scans from the tail of `stagedItems` to locate the earliest index of a trailing suffix whose `type === "mod"` items all match `CODEX_PATCH_ID_RE` (stopping at the last non-patch mod, and keeping any separator that only precedes trailing Codex patches *with* those patches, while placing before trailing separators that follow patches if no non-patch mod follows).
   - **`insertOrMoveModsIntoStage(stagedItems, modsToPlace, dropTarget)`:**
     - `modsToPlace: Array<{ registry_id: string; enabled?: boolean; note?: string }>` sorted in source top-to-bottom order.
     - `dropTarget`:
       - `{ kind: "before" | "after"; itemIndex: number }` (true index in `stagedItems`, accurate even when Right is search/change-filtered)
       - `{ kind: "section"; separatorIndex: number }` (appends to the end of that separator's section—before the next `separator`, or at `findDefaultTailInsertIndex` if it is the final section)
       - `{ kind: "end" }` (inserts at `findDefaultTailInsertIndex(stagedItems)`)
     - Maps any `registry_id` already in `stagedItems` to its existing `PlaysetItemDto` (preserving Right's `enabled` state and `note`), and builds `makeModItemDto(m.registry_id, m.enabled ?? true, m.note ?? "")` for newly added Left mods (carrying over Left's `enabled` flag!).
   - **Meaningful non-drag button destinations:**
     - **Toolbar `Stage Missing (K) →`:** Filters the Left selection to `"only_left"` mods only and inserts them into the pinned Right target section (if set) or `{ kind: "end" }`, then clears those staged IDs from the Left selection. Shared mods in a bulk selection are never dumped to the tail by this button.
     - **Per-row `+ Stage` (on `"only_left"` rows):** If a Right section is pinned as `Target`, inserts into that section; else if the mod matches `CODEX_PATCH_ID_RE`, inserts at `{ kind: "end" }`; otherwise inserts immediately `after` the nearest preceding Left mod that already exists in `stagedRightItems` (or `{ kind: "end" }` if none exists).
     - **Per-row `Align →` (on `"in_both_reordered"` rows):** Anchors strictly on shared mods that are already members of the Left/Stage LIS (`"in_both_same"` / in-order shared mods): repositions the mod immediately `after` the nearest preceding LIS member, or `before` the nearest following LIS member when none precedes it. `"in_both_same"` rows omit any move button.

---

### 4.3 Frontend Two-Pane Workspace (`web/src/components/compare/*` & `PlaysetCompareModal.tsx`)

- **Modal Shell, Props & Header (`PlaysetCompareModal.tsx`):**
  - Extends `PlaysetCompareModalProps` with optional `mods?: ModSummary[]` (default `[]`) and `onActivatedPlayset?: (created: PlaysetDetail) => Promise<void> | void` so `LoadOrderView` threads full mod metadata and triggers `onPlaysetChanged` on creation while existing standalone modal renders stay compatible.
  - Uses `ModalShell` with `closeDisabled={creating}` and `panelClassName="flex h-[90vh] w-[95vw] max-w-[1760px] flex-col rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"`.
  - Header contains title, **`Side-by-Side Builder` | `Diff Summary`** segmented mode toggle, and `Close (×)` button (wired through `handleRequestClose` dirty-confirm guard).
  - Smart default side assignment on open:
    - **Right (Editable Target):** `rightSlug = initialRightSlug ?? fallbackSlug` (the user's active playset).
    - **Left (Read-Only Source):** When `initialLeftSlug` is unset and `!initialLeftSnapshot`, picks the non-active playset with `mod_count > 0` having the newest `updated_at` timestamp (falling back to any other playset, then `fallbackSlug`), avoiding 0-item stub playsets by default.
  - Data hydration:
    - `Current State` (`snapshot === ""`) hydrates `PlaysetItemDto[]` via `api.getPlayset(slug)`.
    - Historical `Snapshot` (`snapshot !== ""`) hydrates `PlaysetItemDto[]` directly from `PlaysetSnapshotDto.items` returned by `api.listPlaysetSnapshots(slug)`.
  - Selector strip:
    - **Left (Source):** Playset `<select>` + Snapshot `<select>` (`Current State` or snapshot) + **`Swap Sides`** button. Changing Left preserves `stagedRightItems` so users can pull mods from multiple source playsets sequentially.
    - **`Swap Sides`:** If `isDirty`, prompts `window.confirm("Discard unsaved staged playset changes?")` first; on confirm (or when clean), swaps `(leftSlug, leftSnapshot)` ↔ `(rightSlug, rightSnapshot)`, re-seeds `stagedRightItems` from the new Right baseline, clears `undoStack` and selections, and refreshes the default `newPlaysetName` (unless manually edited).
    - **Right (Target Baseline):** Playset `<select>` + Snapshot `<select>` (changing Right when `isDirty` prompts `window.confirm("Discard unsaved staged playset changes?")` before resetting `stagedRightItems` and `newPlaysetName`).
- **Left Source Pane (`CompareSourcePane.tsx`):**
  - Search input + filter pills: `All (N)`, `Only in Left (N)`, `Order Differs (N)` (relative order vs. Staged Right), `Added to Stage (N)`.
  - Selection bar: `Select Visible` checkbox (selects visible installed mods, skipping `Not Installed` rows), `K selected` badge, `Clear`, and **`Stage Missing (M) →`** button (enabled when `M > 0` selected mods are `Only in Left`; tooltip names the destination: pinned Right section or end of load order before Codex patches).
  - Scrollable list rendering section separators (with a `Select Section` pill that likewise skips `Not Installed` mods) and mod rows:
    - Checkbox, `#pos`, mod display name (or humanized `ugc_<id>` fallback) + version/conflict micro-badge from `modsById` + amber **`Not Installed`** badge when `!modsById.has(registry_id)`, status pill (`Only in Left`, `Added → #K`, `Order Differs (Right #K)`, `In Right #K`), and contextual single-row button (`+ Stage` on `Only in Left`, `Align →` on `Order Differs`, none on `In Right #K`).
    - `draggable={true}` on mod rows with multi-drag count (`Dragging K mods`) via `dataTransfer` (`application/x-codex-compare-mods`) + shared state ref for Vitest/browser fidelity.
- **Right Staged Target Pane (`CompareTargetPane.tsx`):**
  - Search input + filter pills (`All (N)`, `Changed (C)`, `Enabled`) + **`Undo`** (`undoStack.length`) and **`Reset`** buttons.
  - Scrollable staged load-order list:
    - **Section Separator rows:** colored header bar, **`Target`** pin button (routes Left `+ Stage` / `Stage Missing →` into that section), drop-highlight when dragging over the separator (`Drop at end of "<Title>"`), internal drag handle, and remove (`×`) button.
    - **Mod rows:** checkbox (for bulk internal drag or bulk remove), drag handle, `#stagedPos`, mod name + `registry_id` (plus amber `Not Installed` badge if missing from `modsById`), staged change badge vs. Right baseline (`+ Added`, `Moved (was #N)`, `Toggled`), clickable `enabled` / `disabled` pill toggle, and remove (`×`) button.
    - Clear cyan horizontal insertion bar (`before` top half / `after` bottom half) during drag-over, plus an end-of-list drop zone when empty or dragging below the last row.
- **Diff Summary Mode (`CompareDiffSummary.tsx`):**
  - Preserves the 4-tab compact view (`Moved`, `Added`, `Removed`, `Toggled` + `unchanged` count), explicitly labeled `Left (<Left Label>) vs. Staged Right (<Right Label>)`, with a 1-click **`+ Stage in Right`** button on `Removed` rows (`Only in Left`).
- **Footer Create & Activate Bar:**
  - **New Playset Name** input (defaulting to a unique `${rightName} (Merged)` name, with an inline amber warning if a manually typed name matches an existing playset's name since Paradox Launcher sync matches playsets by name), **staged delta summary vs. Right baseline** (`N mods · E enabled` + `+A added · ~M moved · !T toggled · -R removed` + `· sections edited` when `separatorChanged` is true, or `No staged changes`, plus amber `⚠ U not installed` if `notInstalledStagedCount > 0`), `Cancel`, and **`Create & Load Playset`** button.
  - Disabled guard & busy state: **`Create & Load Playset`** is disabled when `creating`, when `rightLoading` or `rightError !== null`, when `stagedModCount === 0`, or when `!isDirty && !rightSnapshot` (preventing accidental no-op clones of Current State or 0-mod playset activation). While `creating` is true, renders a spinner with `"Creating & indexing…"` + `"Indexing can take up to a minute for large playsets…"`, locks pane mutations (`inert` + `disabled`), and locks modal dismissal.
  - On submit: calls `api.createPlayset({ name, clone_from: rightSlug || undefined, items: stagedRightItems, activate: true })`, awaits `onActivatedPlayset?.(created)` (`App.tsx` refreshes status, active playset, mods, and conflicts; both Compare and top-bar Clone surface `triage_warning` in the toast if present), and closes the modal.

---

### 4.4 What Is Left to the Builder
- Exact Tailwind visual polish on the horizontal drop-line indicator and drag ghost badge.
- Default naming suffix disambiguation (`" (Merged)"`, `" (Merged 2)"`, etc. based on existing `playsets` names).
- Optional keyboard shortcuts inside the lists (e.g. `Alt+ArrowUp` / `Alt+ArrowDown`).

---

## 5. Verification Criteria & Required Tests

1. **Strict item validation & atomic `POST /api/playsets` + `PUT /api/playsets/{slug}` (`tests/test_api.py`):**
   - Creating with `clone_from`, custom `items`, and `activate=True` saves the exact custom `items` (no initial `auto_edit` snapshot churn), copies `clone_from`'s `.triage/<src_slug>.json` sidecar to `<new_slug>.json`, switches `state.active_slug` to `<new_slug>`, and resolves `state.world_index` to the new playset's enabled mods.
   - Duplicate mod `registry_id`s, blank mod `registry_id`s, non-string `registry_id` / `id` / `title` / `color` values (e.g. `list`, `dict`, `int`), unknown `type` values, and `activate=True` with zero mod items return `HTTP 400` and leave **zero** `<new_slug>.json` or `.triage/<new_slug>.json` files on disk (and `PUT /api/playsets/{slug}` rejects malformed types/duplicates before writing).
   - Duplicate or blank separator `id`s are regenerated cleanly without collision.
   - `OSError` inside `copy_triage` during `POST /api/playsets` does not abort activation with `HTTP 500` or orphan an unactivated playset; returns `200` with `triage_warning`.
   - Existing `POST /api/playsets` and `GET /api/playsets/compare` callers behave identically to before.
2. **Pure staging, relative-order & live-diff unit tests (`web/src/__tests__/playsetStaging.test.ts`):**
   - Multi-select insertion preserves Left's top-to-bottom relative mod order regardless of selection click order, and carries over Left's `enabled` state for newly staged mods while preserving Right's `enabled` state and `note` for repositioned mods.
   - Relative-order LIS detection flags only genuinely out-of-relative-order shared mods as `"in_both_reordered"` (e.g. inserting 3 mods above 20 shared mods flags `0` shared mods as `"in_both_reordered"`, while `diffSummary.moved` still reports absolute rank shifts).
   - Dropping `before`/`after` a visible row index while Right is filtered inserts at the true index in `stagedRightItems`; dropping onto a Section Separator appends to the bottom of that section; `"end"` insertion places mods immediately before trailing `^(?:mod\/)?codex_patch_` entries (covering both plain trailing patches and trailing patches with separators).
   - `Stage Missing` ignores already-shared mods in a bulk selection; `+ Stage` places next to the nearest preceding shared Left neighbor when no section is pinned; `Align →` moves a reordered shared mod into Left relative neighbor alignment.
   - Legacy duplicate `registry_id` rows and duplicate separator `id`s are sanitized cleanly on hydration.
3. **Component & end-to-end modal interaction tests (`web/src/__tests__/PlaysetCompareModal.test.tsx` + updated `web/src/__tests__/Views.test.tsx`):**
   - Rewrite `Views.test.tsx` `PlaysetCompareModal` test for client-hydrated Builder + `Diff Summary` toggle, and add dedicated `PlaysetCompareModal.test.tsx` covering: smart default Left pick (skipping empty playsets), `Not Installed` Left row badging & exclusion from `Select Visible` / `Select Section`, `Shift+Click` / checkbox multi-selection, cross-pane drag-and-drop (`dragStart` → `dragOver` → `drop`), `Stage Missing →` / `+ Stage` / `Align →` actions, internal Right toggle/remove/Undo/Reset, switching Left source while keeping staged Right edits, dirty-close & `Swap Sides` `window.confirm` guards, disabled `Create & Load Playset` when clean or empty (0 mods), and `Create & Load Playset` calling `api.createPlayset` with `{ name, clone_from, items, activate: true }` and triggering playset reload.
