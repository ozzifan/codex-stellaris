# Side-by-Side Playset Compare & Staging Merge Builder Implementation Plan

> **For agentic workers:** Implement this plan task-by-task using TDD. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Upgrade Compare Playsets & Snapshots into a two-pane side-by-side staging builder that supports multi-select drag-and-drop (and keyboard/button staging) from a read-only Left source into an editable Right target load order, then atomically saves and activates the result as a new playset inheriting Right's triage sidecar.

**Architecture:** Share one strict playset-item validator across `POST /api/playsets` and `PUT /api/playsets/{slug}`, and extend `POST /api/playsets` under `state._lock` to accept custom `items` and `activate: bool = False` with non-fatal `copy_triage` `OSError` handling. On the frontend, isolate pure staging, Longest Increasing Subsequence (LIS) relative-order comparison, and live diff computation in `web/src/utils/playsetStaging.ts`, and render the wide `95vw × 90vh` (`max-w-[1760px]`) workspace through `PlaysetCompareModal.tsx` plus focused subcomponents in `web/src/components/compare/`.

**Tech Stack:** Python 3.11+, FastAPI, Pydantic v2, pytest, Ruff; React 19, TypeScript, Tailwind CSS v4, Lucide React, Vitest, React Testing Library, ESLint.

**Spec:** `docs/specs/2026-12-19-side-by-side-playset-compare-builder-design.md`

## Global Constraints

- Display name is `Codex: Stellaris`; CLI command is `codex-stellaris`; Python package is `stellaris_codex`.
- Never emit or persist duplicate mod `registry_id` rows or non-string `registry_id` / `id` / `title` / `color` / `note` fields; reject invalid payloads with `HTTP 400` before writing `playsets/<slug>.json` or `.triage/<slug>.json`.
- Keep local Codex patches (`CODEX_PATCH_ID_RE = /^(?:mod\/)?codex_patch_/i`) after unanchored `Stage Missing →` / `end` insertions.
- Preserve `GET /api/playsets/compare` and `api.comparePlaysets` intact for backward compatibility.
- Keep `stellaris_codex/static/` rebuilt in sync with `web/src/`, and keep `CHANGELOG.md` (`## [Unreleased]`), `README.md`, and `ARCHITECTURE.md` updated in the same branch.
- Do not include external workflow-tool or sibling-project names in tracked files or commit messages.

## Review Focus

1. **Malformed non-string or unknown-type item payloads on `POST /api/playsets` and `PUT /api/playsets/{slug}`** (`registry_id: ["x"]`, `type: "group"`, `title: 123`, `enabled: "yes"`): must return `HTTP 400` before writing to disk so `resolve_active()` and subsequent server startups cannot crash with `TypeError` (pinned in Task 1).
2. **Rank-shift noise when mods are inserted above 100+ shared mods**: shared mods whose relative order did not change must stay `"in_both_same"` in the Left builder filter via LIS, while `diffSummary.moved` preserves classic 1-based rank shifts (pinned in Task 2).
3. **Dropping `before` / `after` a visible row while the Right pane is search-filtered or `Changed`-filtered**: must splice at the row's true index in `stagedRightItems` rather than its filtered visible index (pinned in Task 2 and Task 3).
4. **Unanchored tail insertion when Codex patches and separators appear at the tail of `stagedRightItems`**: `findDefaultTailInsertIndex` must place newly staged mods before trailing `codex_patch_*` rows and any trailing separator block that contains no non-patch mods after it (pinned in Task 2).
5. **Out-of-order async `getPlayset` responses when switching Left/Right playset selectors rapidly**: stale responses from an earlier selector value must be discarded without overwriting the newer selection or staged edits (pinned in Task 3).

---

## File Structure

- **Backend (`Task 1`):**
  - Modify `stellaris_codex/playsets/store.py` — add `parse_and_validate_playset_items(raw_items: Sequence[Any]) -> list[PlaysetItem]`.
  - Modify `stellaris_codex/api/schemas.py` — add `items: list[dict[str, Any]] | None = None` and `activate: bool = False` to `CreatePlaysetRequest`.
  - Modify `stellaris_codex/api/routers/playsets.py` — wire `parse_and_validate_playset_items` into `create_playset` and `update_playset`; support `items`, `activate`, zero-mod activation guard, `create_auto_snapshot=False`, and `OSError`-resilient `copy_triage` (`triage_warning`) in `create_playset`.
  - Modify `tests/test_api.py` — add API tests for atomic create+triage+activate, malformed-type/duplicate/zero-mod `400` rollback guarantees on `POST` and `PUT`, separator ID deduplication, and `copy_triage` `OSError` resilience.
- **Frontend Staging Engine (`Task 2`):**
  - Create `web/src/utils/playsetStaging.ts` — typed item factories, hydration sanitizer, LIS relative-order + dual-delta comparator (`stageDelta` vs. `leftVsStage`), trailing Codex patch anchor finder, drag/button insertion and neighbor-alignment helpers, smart default Left playset selector, and merged playset name suggester.
  - Create `web/src/__tests__/playsetStaging.test.ts` — unit tests covering every pure staging rule and Review Focus items 2, 3, and 4.
- **Frontend Two-Pane Workspace, Bundle & Docs (`Task 3`):**
  - Modify `web/src/api/types.ts` & `web/src/api/client.ts` — extend `api.createPlayset` request/response types (`items`, `activate`, `activated`, `triage_warning`).
  - Create `web/src/components/compare/CompareSourcePane.tsx` — Left read-only source list with search, `All / Only in Left / Order Differs / Added to Stage` filters, `Not Installed` badges (excluded from `Select Visible` / `Select Section`), multi-select, multi-drag, `Stage Missing (M) →`, `+ Stage`, and `Align →`.
  - Create `web/src/components/compare/CompareTargetPane.tsx` — Right editable staged list with search, `All / Changed / Enabled` filters, `Undo` / `Reset`, section separator `Target` pin & section-drop highlight, internal drag-reorder, `before`/`after` drop indicator, inline `enabled` toggle, and row remove (`×`).
  - Create `web/src/components/compare/CompareDiffSummary.tsx` — live 4-tab `Left vs. Staged Right` summary (`Moved`, `Added`, `Removed`, `Toggled`) with `+ Stage in Right` on `Removed` rows.
  - Modify `web/src/components/PlaysetCompareModal.tsx` — `95vw × 90vh` (`max-w-[1760px]`) two-mode modal shell, smart Left/Right default assignment, stale-response-safe `getPlayset` / snapshot hydration, `Undo` stack (`Ctrl+Z` + button), dirty-confirm guards on close / `Swap Sides` / Right selector change, and footer `Create & Load Playset` bar.
  - Modify `web/src/views/LoadOrderView.tsx` — pass `mods` and `onActivatedPlayset` to `PlaysetCompareModal`.
  - Modify `web/src/__tests__/Views.test.tsx` & create `web/src/__tests__/PlaysetCompareModal.test.tsx` — update existing modal test and add comprehensive Builder/Summary interaction tests.
  - Modify `README.md`, `CHANGELOG.md`, `ARCHITECTURE.md`, and rebuild `stellaris_codex/static/`.

---

### Task 1: Shared Strict Playset Item Validator & Atomic `POST /api/playsets`

**Files:**
- Modify: `stellaris_codex/playsets/store.py:58-75,120-140`
- Modify: `stellaris_codex/api/schemas.py:10-20`
- Modify: `stellaris_codex/api/routers/playsets.py:47-48,78-115,283-314`
- Test: `tests/test_api.py`

**Interfaces:**
- Consumes: `Playset`, `PlaysetItem` (`stellaris_codex/model/types.py`), `find_duplicate_mod_registry_ids` (`stellaris_codex/playsets/store.py`), `PlaysetTriageStore.copy_triage` (`stellaris_codex/playsets/triage.py`).
- Produces:
  - `parse_and_validate_playset_items(raw_items: Sequence[Any]) -> list[PlaysetItem]` in `stellaris_codex/playsets/store.py` (raises `ValueError` with descriptive message on invalid item structure, types, blank `registry_id`, or duplicate mod `registry_id`s; ensures unique non-empty `id` on every `"separator"`).
  - `CreatePlaysetRequest(name: str, slug: str | None = None, clone_from: str | None = None, items: list[Any] | None = None, activate: bool = False)` and `UpdatePlaysetRequest(name: str | None = None, items: list[Any] | None = None)` in `stellaris_codex/api/schemas.py`.
  - `POST /api/playsets` response dict: `{**asdict(ps), "activated": bool}` plus `"triage_warning": str` when `copy_triage` raises `OSError`.

- [ ] **Step 1: Write failing API tests in `tests/test_api.py`**

Add tests at the end of `tests/test_api.py` (using `TestClient(app, base_url="http://127.0.0.1:8765")`):
1. `test_create_playset_with_custom_items_triage_copy_and_activate(tmp_path)`:
   - Seed an installation with two mods (`mod_a`, `mod_b`), create source playset `"base-pack"` containing `[mod_a]`, record a conflict acceptance or ignored validation entry in `app.state.codex.triage_store` for `"base-pack"`, then `POST /api/playsets` with `{"name": "Merged Pack", "clone_from": "base-pack", "items": [{"type": "separator", "title": "Core"}, {"type": "mod", "registry_id": mod_a, "enabled": True}, {"type": "mod", "registry_id": mod_b, "enabled": True}], "activate": True}`.
   - Assert `status_code == 200`, `resp["slug"] == "merged-pack"`, `resp["activated"] is True`, `resp["source"] == "merge:base-pack"`, `resp["items"][0]["id"].startswith("sep-")`, `[i["registry_id"] for i in resp["items"] if i["type"] == "mod"] == [mod_a, mod_b]`, `app.state.codex.active_slug == "merged-pack"`, `app.state.codex.store.list_snapshots("merged-pack") == []` (no `auto_edit` snapshot churn), and `app.state.codex.triage_store.load_triage("merged-pack")` inherited `"base-pack"`'s triage entries.
2. `test_playset_item_validation_rejects_malformed_types_and_duplicates_without_writing_files(tmp_path)`:
   - Exercise `POST /api/playsets` (with `slug="bad-pack"`, `clone_from` existing slug, `activate=True`) across bad `items` payloads: duplicate `registry_id`, blank `"   "` `registry_id`, `registry_id: ["list"]`, `type: "folder"`, `enabled: "yes"`, `title: {"bad": 1}`, `color: 42`, and `items: []` with `activate=True` (and separator-only `items` with `activate=True`).
   - Assert every call returns `status_code == 400`, `(app.state.codex.playsets_dir / "bad-pack.json").exists() is False`, and `(app.state.codex.playsets_dir / ".triage" / "bad-pack.json").exists() is False`.
   - Also exercise `PUT /api/playsets/{existing_slug}` with `registry_id: ["list"]` and `type: "unknown"` and assert `status_code == 400` and the on-disk playset JSON remains unchanged.
   - Verify duplicate/blank separator `id`s (`[{"type": "separator", "id": "dup"}, {"type": "separator", "id": "dup"}, {"type": "separator", "id": ""}]`, `activate=False`) succeed (`200`) and produce 3 distinct non-empty separator `id`s.
3. `test_create_playset_copy_triage_oserror_activates_with_warning(tmp_path, monkeypatch)`:
   - Monkeypatch `app.state.codex.triage_store.copy_triage` to raise `OSError("disk full")` and `POST /api/playsets` with `clone_from`, valid 1-mod `items`, and `activate=True`.
   - Assert `status_code == 200`, `resp["activated"] is True`, `"disk full" in resp["triage_warning"]`, and `app.state.codex.active_slug == resp["slug"]`.

- [ ] **Step 2: Run the new tests to verify they fail**

Run:
```powershell
Set-Location "E:\Projects\Stellaris Codex"; pytest tests/test_api.py -k "create_playset_with_custom_items or playset_item_validation_rejects or copy_triage_oserror" -v
```
Expected: FAIL (`CreatePlaysetRequest` ignores `items`/`activate`, malformed types are not rejected with `400`).

- [ ] **Step 3: Implement `parse_and_validate_playset_items` and extend `CreatePlaysetRequest` + `create_playset` / `update_playset`**

1. In `stellaris_codex/playsets/store.py`, implement `parse_and_validate_playset_items(raw_items: Sequence[Any]) -> list[PlaysetItem]`:
   - Reject non-list/sequence or non-`dict` elements with `ValueError`.
   - Default `item_type = "mod"` only when `raw.get("type")` is `None`; otherwise require `raw["type"] in ("mod", "separator")`.
   - For `"mod"`: require `isinstance(raw.get("registry_id"), str)` and non-empty `.strip()`; require `enabled` (when not `None`) to be `bool`; require `note` (when not `None`) to be `str`.
   - For `"separator"`: require `id`, `title`, `color` (when not `None`) to be `str`; require `collapsed` (when not `None`) to be `bool`; track `seen_sep_ids: set[str]` and replace missing, whitespace-only, or already-seen `id` values with a unique `f"sep-{uuid4().hex[:8]}"`.
   - Run `dups = find_duplicate_mod_registry_ids(items)` and raise `ValueError(f"Duplicate mod registry_id in playset: {dups[0]}")` if non-empty.
2. In `stellaris_codex/api/schemas.py`, set `items: list[Any] | None = None` on both `CreatePlaysetRequest` (alongside `activate: bool = False`) and `UpdatePlaysetRequest` so `parse_and_validate_playset_items` returns `HTTP 400` uniformly for non-dict item entries as well as malformed fields.
3. In `stellaris_codex/api/routers/playsets.py`:
   - In `create_playset`: validate `clone_from` (if set) and `parse_and_validate_playset_items(req.items)` (if `req.items is not None`, converting `ValueError` → `HTTPException(400, str(exc))`) and check `if req.items is not None and req.activate and not any(i.type == "mod" for i in items): raise HTTPException(400, "Cannot activate a staged playset with zero mods.")` **before** `state.store.save_playset(ps, create_auto_snapshot=False)`.
   - Wrap `state.triage_store.copy_triage(src_slug, ps.slug)` in `try ... except OSError as exc:` storing `triage_warning`.
   - When `req.activate or state.active_slug is None`, call `state._save_active_slug(ps.slug)` and `state.resolve_active()`.
   - Return `{**asdict(ps), "activated": state.active_slug == ps.slug, **({"triage_warning": triage_warning} if triage_warning else {})}`.
   - In `update_playset`: replace `[_item_from_dict(item) for item in req.items]` + separate duplicate check with `parse_and_validate_playset_items(req.items)` (`ValueError` → `HTTPException(400, str(exc))`), and keep `find_duplicate_mod_registry_ids(ps.items)` check when `req.items is None`.

- [ ] **Step 4: Run backend tests and linter to verify**

Run:
```powershell
Set-Location "E:\Projects\Stellaris Codex"; ruff check stellaris_codex tests; pytest
```
Expected: `ruff` clean (`0` errors) and all pytest tests PASS.

- [ ] **Step 5: Commit Task 1**

```powershell
Set-Location "E:\Projects\Stellaris Codex"; git add stellaris_codex/playsets/store.py stellaris_codex/api/schemas.py stellaris_codex/api/routers/playsets.py tests/test_api.py; git commit -m "feat(api): add strict playset item validation and atomic create-and-activate"
```

---

### Task 2: Pure Playset Staging, LIS Relative-Order & Live-Diff Engine

**Files:**
- Create: `web/src/utils/playsetStaging.ts`
- Create: `web/src/__tests__/playsetStaging.test.ts`

**Interfaces:**
- Consumes: `ModSummary`, `PlaysetDiffResponse`, `PlaysetItemDto`, `PlaysetSummary` from `web/src/api/types.ts`.
- Produces (exported from `web/src/utils/playsetStaging.ts`):
  - `CODEX_PATCH_ID_RE: RegExp` (`/^(?:mod\/)?codex_patch_/i`)
  - `LeftModStatus = "only_left" | "added_to_stage" | "in_both_reordered" | "in_both_same"`
  - `StageModEntry = { registry_id: string; enabled?: boolean; note?: string }`
  - `StageDropTarget = { kind: "before" | "after"; itemIndex: number } | { kind: "section"; separatorIndex: number } | { kind: "end" }`
  - `LeftRowAnnotation = { leftPos: number; stagedPos: number | null; status: LeftModStatus; enabledInLeft: boolean; enabledInStage: boolean | null; toggledVsStage: boolean; installed: boolean }`
  - `RightRowAnnotation = { stagedPos: number; basePos: number | null; added: boolean; moved: boolean; toggled: boolean; changed: boolean; installed: boolean }`
  - `StageDeltaSummary = { totalMods: number; enabledMods: number; added: number; moved: number; toggled: number; removed: number; separatorChanged: boolean; isDirty: boolean; notInstalledStagedCount: number }`
  - `StageComparison = { leftByRegId: Map<string, LeftRowAnnotation>; rightByRegId: Map<string, RightRowAnnotation>; leftCounts: { all: number; onlyLeft: number; reordered: number; addedToStage: number }; stageDelta: StageDeltaSummary; diffSummary: PlaysetDiffResponse }`
  - `makeModItemDto(registryId: string, enabled?: boolean, note?: string): PlaysetItemDto`
  - `makeSeparatorItemDto(title: string, id?: string | null, color?: string | null, collapsed?: boolean): PlaysetItemDto`
  - `sanitizeStageItems(items: PlaysetItemDto[]): PlaysetItemDto[]`
  - `findDefaultTailInsertIndex(stagedItems: PlaysetItemDto[]): number`
  - `computeStageComparison(params: { leftItems: PlaysetItemDto[]; baseRightItems: PlaysetItemDto[]; stagedRightItems: PlaysetItemDto[]; modsById: ReadonlyMap<string, ModSummary>; leftLabel?: string; rightLabel?: string }): StageComparison`
  - `insertOrMoveModsIntoStage(stagedItems: PlaysetItemDto[], modsToPlace: StageModEntry[], dropTarget: StageDropTarget): PlaysetItemDto[]`
  - `stageMissingMods(params: { leftItems: PlaysetItemDto[]; stagedItems: PlaysetItemDto[]; selectedRegistryIds: ReadonlySet<string>; targetSeparatorId: string | null }): PlaysetItemDto[]`
  - `stageSingleLeftMod(params: { leftItems: PlaysetItemDto[]; stagedItems: PlaysetItemDto[]; registryId: string; targetSeparatorId: string | null }): PlaysetItemDto[]`
  - `alignSharedModToLeftNeighbor(params: { leftItems: PlaysetItemDto[]; stagedItems: PlaysetItemDto[]; registryId: string }): PlaysetItemDto[]`
  - `pickSmartDefaultLeftSlug(playsets: PlaysetSummary[], rightSlug: string): string`
  - `suggestMergedPlaysetName(rightName: string, existingPlaysets: PlaysetSummary[]): string`

- [ ] **Step 1: Write failing unit tests in `web/src/__tests__/playsetStaging.test.ts`**

Create `web/src/__tests__/playsetStaging.test.ts` testing:
1. `sanitizeStageItems`: deduplicates duplicate mod `registry_id`s on first occurrence, populates nullable `PlaysetItemDto` fields, and assigns unique IDs to blank or duplicate separators.
2. `computeStageComparison`:
   - `stageDelta` is clean (`isDirty === false`, `+0 ~0 !0 -0`) when `stagedRightItems` equals `baseRightItems` even when `leftItems` differs completely; removing a Right-only mod increments `stageDelta.removed`, toggling increments `stageDelta.toggled`, editing/removing a separator sets `separatorChanged` & `isDirty`, and uninstalled staged mods increment `notInstalledStagedCount`.
   - LIS relative order: when `leftItems` has 20 mods `m1..m20` and `stagedRightItems` prepends 3 new mods `x1..x3` before `m1..m20`, **zero** shared mods are `"in_both_reordered"` (`leftCounts.reordered === 0`), while `diffSummary.moved` has length `20` (classic 1-based rank parity with `diff.py`). When `m15` is moved before `m2`, only `m15` is flagged `"in_both_reordered"`.
3. `findDefaultTailInsertIndex` & `insertOrMoveModsIntoStage`:
   - Multi-select drop preserves incoming Left order, carries Left's `enabled: false` for newly staged mods (`P3-10`), and repositions already-present Right mods preserving their Right `enabled` state and `note` with zero duplicates.
   - Dropping `{ kind: "before" | "after", itemIndex }` uses the true `stagedItems` index (verified on a non-contiguous index representing a filtered Right view).
   - Dropping `{ kind: "section", separatorIndex }` appends to the end of that section (before the next separator, or before trailing Codex patches if it is the last section).
   - `findDefaultTailInsertIndex` places new mods before trailing `mod/codex_patch_a.mod` and `codex_patch_b.mod`, before a trailing `"Patches"` separator that heads only Codex patches, and before a trailing empty separator that follows trailing Codex patches.
4. `stageMissingMods`, `stageSingleLeftMod`, `alignSharedModToLeftNeighbor`, `pickSmartDefaultLeftSlug`, `suggestMergedPlaysetName`:
   - `stageMissingMods` stages only `"only_left"` mods from a mixed selection, leaving shared mods untouched.
   - `stageSingleLeftMod` inserts into the pinned separator when `targetSeparatorId` matches, or immediately after the nearest preceding shared Left neighbor when unpinned.
   - `alignSharedModToLeftNeighbor` moves an `"in_both_reordered"` mod right after its nearest preceding shared Left neighbor (or before the first shared neighbor when it is first in Left).
   - `pickSmartDefaultLeftSlug` skips a 0-mod playset (`4-6-2-new-game`) and picks the most recently updated non-empty non-Right playset.
   - `suggestMergedPlaysetName` returns `"Codex Collection (Merged)"`, then `"Codex Collection (Merged 2)"` when `"Codex Collection (Merged)"` already exists.

- [ ] **Step 2: Run Vitest on `playsetStaging.test.ts` to verify failure**

Run:
```powershell
Set-Location "E:\Projects\Stellaris Codex\web"; npx vitest run src/__tests__/playsetStaging.test.ts
```
Expected: FAIL (`Cannot find module '../utils/playsetStaging'`).

- [ ] **Step 3: Implement `web/src/utils/playsetStaging.ts`**

Key algorithmic details not fully fixed by signatures alone:
- **LIS for `"in_both_reordered"`:** Collect shared mods in Left encounter order as `shared = [{ regId, stagedPos }]`. Compute standard $O(n \log n)$ Longest Increasing Subsequence over `stagedPos` (breaking ties deterministically toward earlier indices so the maximum set of already-ordered mods stays `"in_both_same"`). Shared mods in the LIS get `"in_both_same"`; shared mods outside the LIS get `"in_both_reordered"`.
- **`findDefaultTailInsertIndex(stagedItems)`:** Find the index `lastRegularModIdx` of the last `type === "mod"` item whose `registry_id` does **not** match `CODEX_PATCH_ID_RE`. If no Codex patch mod appears after `lastRegularModIdx`, return `stagedItems.length`. Otherwise let `firstTrailingPatchIdx` be the first Codex patch mod after `lastRegularModIdx`; if `firstTrailingPatchIdx - 1 > lastRegularModIdx` (meaning one or more separators sit between the last regular mod and the first trailing Codex patch), return `lastRegularModIdx + 1` so patch-section headers stay grouped with the trailing patches; else return `firstTrailingPatchIdx`.

- [ ] **Step 4: Run Vitest, TypeScript check, and ESLint**

Run:
```powershell
Set-Location "E:\Projects\Stellaris Codex\web"; npx vitest run src/__tests__/playsetStaging.test.ts; npx tsc -b --noEmit; npm run lint
```
Expected: all tests in `playsetStaging.test.ts` PASS, `0` type or lint errors.

- [ ] **Step 5: Commit Task 2**

```powershell
Set-Location "E:\Projects\Stellaris Codex"; git add web/src/utils/playsetStaging.ts web/src/__tests__/playsetStaging.test.ts; git commit -m "feat(web): add playset staging, LIS relative-order, and live diff engine"
```

---

### Task 3: Two-Pane Side-by-Side Compare Workspace, Bundle & Documentation

**Files:**
- Modify: `web/src/api/types.ts:96-103`
- Modify: `web/src/api/client.ts:164-174`
- Create: `web/src/components/compare/CompareSourcePane.tsx`
- Create: `web/src/components/compare/CompareTargetPane.tsx`
- Create: `web/src/components/compare/CompareDiffSummary.tsx`
- Modify: `web/src/components/PlaysetCompareModal.tsx`
- Modify: `web/src/views/LoadOrderView.tsx:1561-1570`
- Modify: `web/src/__tests__/Views.test.tsx:830-926`
- Create: `web/src/__tests__/PlaysetCompareModal.test.tsx`
- Modify: `README.md`, `CHANGELOG.md`, `ARCHITECTURE.md`
- Rebuild: `stellaris_codex/static/`

**Interfaces:**
- Consumes: Task 1 `POST /api/playsets` (`items`, `activate`, `activated`, `triage_warning`) and Task 2 exports from `web/src/utils/playsetStaging.ts`.
- Produces:
  - `CreatePlaysetResponse extends PlaysetDetail { activated?: boolean; triage_warning?: string }` in `web/src/api/types.ts` and `api.createPlayset(payload: { name: string; slug?: string; clone_from?: string; items?: PlaysetItemDto[]; activate?: boolean }): Promise<CreatePlaysetResponse>` in `web/src/api/client.ts`.
  - `PlaysetCompareModalProps`:
    ```ts
    interface PlaysetCompareModalProps {
      open: boolean;
      currentSlug: string | null;
      playsets: PlaysetSummary[];
      mods?: ModSummary[];
      initialLeftSlug?: string;
      initialRightSlug?: string;
      initialLeftSnapshot?: string;
      initialRightSnapshot?: string;
      onActivatedPlayset?: (created: CreatePlaysetResponse) => Promise<void> | void;
      onClose: () => void;
    }
    ```
  - Shared drag payload MIME `"application/x-codex-compare-mods"` (`JSON.stringify({ source: "left" | "right", mods: StageModEntry[], separatorIndex?: number })`) paired with an in-memory drag ref passed between `PlaysetCompareModal`, `CompareSourcePane`, and `CompareTargetPane` so both real browsers and JSDOM `fireEvent.dragStart`/`dragOver`/`drop` tests work identically.

- [ ] **Step 1: Write failing component tests in `web/src/__tests__/PlaysetCompareModal.test.tsx` and update `web/src/__tests__/Views.test.tsx`**

1. In `web/src/__tests__/Views.test.tsx` (`L830-926`):
   - Add `getPlayset: vi.fn()` to the `vi.mock("../api/client")` object if not already mocked there, mock `api.getPlayset` for `"default"` and `"alt"` matching the test's 4 delta categories (`Moved`, `Added`, `Removed`, `Toggled` + unchanged mods), verify the modal opens in `Side-by-Side Builder` mode with `"default"` on Right (Target) and `"alt"` on Left (Source), and click the `Diff Summary` mode button to verify the summary counts and 4 tabs render.
2. Create `web/src/__tests__/PlaysetCompareModal.test.tsx` covering:
   - Smart default Left selection skipping an empty playset (`mod_count: 0`) in favor of the newest non-empty non-active playset (`P2-2`).
   - `Not Installed` Left rows (`!modsById.has(regId)`): render `"Not Installed"` badge, are skipped by `Select Visible` and `Select Section`, and show `"1 not installed"` warning in the footer if manually staged (`P2-5`).
   - Multi-select (`Checkbox` + `Shift+Click`) and cross-pane drag-and-drop (`fireEvent.dragStart` on Left row → `fireEvent.dragOver` / `fireEvent.drop` on a Right row, including while Right is filtered to `Changed` or search text) preserving Left relative mod order and repositioning already-present Right mods without duplicates (`Review Focus #3`).
   - Non-drag actions: `Stage Missing (M) →` ignoring shared mods in selection, `+ Stage` inserting after the nearest preceding shared Left neighbor (or into pinned `Target` section), and `Align →` on `Order Differs` rows (`P2-4`, `P3-2`).
   - Right-pane editing: inline `enabled` toggle, row remove (`×`), `Undo` button + `Reset` button, switching Left playset while preserving `stagedRightItems`, dirty `window.confirm` guard on close / `Swap Sides` / Right playset change, and out-of-order `getPlayset` promise resolution ignored when switching Left playset rapidly (`Review Focus #5`).
   - Footer `Create & Load Playset`: disabled when clean on Current State or when `0` mods remain; enabled after staging edits; submits `api.createPlayset({ name, clone_from: rightSlug, items: stagedRightItems, activate: true })`, invokes `onActivatedPlayset`, and closes without triggering the dirty-discard confirm.

- [ ] **Step 2: Run Vitest on the two test files to verify failure**

Run:
```powershell
Set-Location "E:\Projects\Stellaris Codex\web"; npx vitest run src/__tests__/PlaysetCompareModal.test.tsx src/__tests__/Views.test.tsx
```
Expected: FAIL (`PlaysetCompareModal` still renders the old single-column diff view).

- [ ] **Step 3: Implement API client types, `CompareSourcePane`, `CompareTargetPane`, `CompareDiffSummary`, `PlaysetCompareModal`, and `LoadOrderView` wiring**

1. Update `web/src/api/types.ts` (`CreatePlaysetResponse`) and `web/src/api/client.ts` (`api.createPlayset`).
2. Create `web/src/components/compare/CompareSourcePane.tsx`, `CompareTargetPane.tsx`, and `CompareDiffSummary.tsx`:
   - Keep each component focused (<350 lines) with accessible `aria-label`s on controls, checkboxes, filter pills, drag rows, and action buttons.
   - In `CompareTargetPane.tsx`, compute `before` vs. `after` drop indicator from pointer `clientY` relative to row `getBoundingClientRect()` midpoint (defaulting to `"before"` when `height === 0` in JSDOM unless `data-drop-position` / bottom-half `clientY` is passed), and highlight section separator drops (`{ kind: "section", separatorIndex }`).
3. Upgrade `web/src/components/PlaysetCompareModal.tsx`:
   - Guard async `api.getPlayset` / `api.listPlaysetSnapshots` effects with cleanup cancellation flags (`let cancelled = false`) per effect run so rapid Left/Right selector changes never apply stale responses.
   - Push deep-cloned `stagedRightItems` onto a 30-entry `undoStack` before every staging mutation; support `Undo` button, `Ctrl+Z` / `Cmd+Z` (skipping text-entry inputs, `<textarea>`, and `contentEditable` elements while allowing checkboxes and `<select>` dropdowns), and `Reset`.
   - Wire `ModalShell` with `closeDisabled={creating}` and `onClose={handleRequestClose}` (`window.confirm("Discard unsaved staged playset changes?")` when `stageDelta.isDirty`).
4. In `web/src/views/LoadOrderView.tsx:1561-1569`, pass `mods={mods}` and:
   ```tsx
   onActivatedPlayset={async (created) => {
     const warn = created.triage_warning ? ` (${created.triage_warning})` : "";
     await onPlaysetChanged?.(`Created and loaded playset "${created.name}".${warn}`);
   }}
   ```

- [ ] **Step 4: Update documentation (`README.md`, `CHANGELOG.md`, `ARCHITECTURE.md`) and rebuild `stellaris_codex/static/`**

1. `CHANGELOG.md`: Add an `### Added` (and `### Security & Hardening` / `### Fixed` note for strict `parse_and_validate_playset_items` on `POST`/`PUT`) entry under `## [Unreleased]` describing the Side-by-Side Playset Compare & Staging Merge Builder and atomic `POST /api/playsets` create-and-activate.
2. `README.md`: Update the **Playset Snapshots, Undo & Compare** bullet under `## Features` to document the two-pane Side-by-Side Compare & Staging Builder (multi-select drag-and-drop, `Stage Missing` / `Align`, relative-order filtering, live `Diff Summary` toggle, and `Create & Load Playset` inheriting conflict/validation triage).
3. `ARCHITECTURE.md`: Mention `web/src/components/compare/` and `web/src/utils/playsetStaging.ts` alongside the existing modular frontend directories under `## Frontend (web/src/)`.
4. Build the production static bundle from `web/` (`npm run build`).

- [ ] **Step 5: Run full frontend + backend verification and bundle sync check**

Run:
```powershell
Set-Location "E:\Projects\Stellaris Codex\web"; npm run lint; npm test; npm run build; Set-Location "E:\Projects\Stellaris Codex"; ruff check stellaris_codex tests; pytest
```
Expected: `0` ESLint errors, all Vitest suites PASS, Vite build succeeds into `stellaris_codex/static/`, `0` Ruff errors, and all pytest suites PASS.

- [ ] **Step 6: Commit Task 3**

```powershell
Set-Location "E:\Projects\Stellaris Codex"; git add web/ stellaris_codex/static/ README.md CHANGELOG.md ARCHITECTURE.md; git commit -m "feat(compare): build side-by-side playset compare and staging merge builder"
```
