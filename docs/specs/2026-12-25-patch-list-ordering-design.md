# Patch List Ordering, Pending Count, & Stable Card Positions — Design Specification

**Date:** 2026-12-25  
**Feature Slug:** `patch-list-ordering`  
**Workflow Kind:** `feature`  
**Parent Project:** Codex: Stellaris (`stellaris_codex`)

---

## 1. Goal & Scope

Make the **Patch Builder** sidebar easier to scan when managing many local patch mods by surfacing patches that need user action at the top, counting undeployed patches in the tab's pending badge, and keeping card positions stable after in-place actions so the user never clicks the wrong card's **Delete** button.

**Frontend-only change:** `web/src/App.tsx`, `web/src/views/PatchBuilderView.tsx`, frontend unit tests, rebuilt `stellaris_codex/static/`, and documentation (`CHANGELOG.md`, `docs/steam-changenotes.md`). No backend or API changes.

---

## 2. Approaches Considered

| Approach | Summary | Trade-offs |
|---|---|---|
| **1. Frontend grouping + mount-snapshotted order in `PatchBuilderView.tsx` (Selected)** | Group and sort `patches` client-side using `p.deployed`, `p.needs_deploy`, and `enabledModIds` (already computed in `App.tsx`). Snapshot the sorted order on mount so cards do not jump after **Deploy** / **Redeploy** / **Undeploy** until the tab is next opened. | Zero backend/API changes, keeps `GET /api/patches` simple, prevents misclick hazards near **Delete**, and re-sorts naturally whenever the user leaves and returns to Patch Builder. |
| 2. Backend-sorted `GET /api/patches` | Sort patches in `PatchWorkspace.list_patches()` or the router using active playset state. | Couples workspace listing to active playset state, still requires frontend position-freezing to avoid cursor jumps after Deploy, and adds unnecessary backend churn. Rejected. |
| 3. Live re-sort on every `patches` update | Re-run the group sort immediately after Deploy/Undeploy without holding positions. | A deployed card immediately moves down to another group, pulling the next card's **Delete** button directly under the user's cursor. Rejected. |

---

## 3. Detailed Design

### 3.1 Group Order & Headings (`web/src/views/PatchBuilderView.tsx`)

Pass two required props from `web/src/App.tsx` into `PatchBuilderView` (`App.tsx` is the only production caller):

- `enabledModIds: ReadonlySet<string>` (already memoized at `App.tsx:861` and passed to `ValidateView`, `ConflictDiffDrawer`, and `EntityInspectorDrawer`).
- `activePlaysetSlug: string | null` (e.g. `activePlayset?.slug ?? null`), used to detect when the active playset finishes loading or is switched.

Classify each `PatchSummary` into four ordered buckets (first match wins):

1. **Not Deployed** (`!p.deployed`)
2. **Unpublished Changes** (`p.deployed && p.needs_deploy`)
3. **Deployed, not in playset** (`p.deployed && !p.needs_deploy && !enabledModIds.has(p.registry_id)`)
4. **Deployed** (all remaining patches — deployed, up to date, and enabled in the active playset)

Within each group, sort case-insensitively by `p.name` (using `localeCompare` with `sensitivity: "base"`, falling back to `p.slug` on ties).

Render each **non-empty** group with a real heading element (e.g. `<h3>`) showing the group label and count (e.g. `Not Deployed (2)`, `Unpublished Changes (1)`, `Deployed, not in playset (1)`, `Deployed (8)`), so tests and assistive tech can target headings unambiguously instead of colliding with card badge text. Empty groups are omitted.

### 3.2 Stable Card Positions While the Tab Stays Open

All status and playset-membership changes for already-listed patches (**Deploy**, **Redeploy**, **Undeploy**, **Save & Commit**, **Revert**, **Restore**, etc.) keep each card's position frozen until the user leaves and reopens the **Patch Builder** tab (or switches the active playset). Cards update their own status badges and action buttons immediately in place, **without shifting neighboring cards under the cursor**.

Implementation outline:
- Maintain a `pinnedOrderRef` holding both the pinned map and the `activePlaysetSlug` it was built for:
  ```ts
  type PinnedState = {
    playsetSlug: string | null;
    entries: Map<string, { group: PatchGroupKey; rank: number }>;
  };
  ```
- Build (or rebuild) `pinnedOrderRef` whenever:
  1. It is `null` on the first non-empty `patches` render after mount, **or**
  2. `activePlaysetSlug` differs from `pinnedOrderRef.current.playsetSlug` (this handles both initial load where `patches` arrives before `activePlayset` in `App.tsx:492-519`, and switching the active playset from the top bar while Patch Builder is open).
- While mounted and `activePlaysetSlug` is unchanged:
  - Patches already in `pinnedOrderRef.current.entries` keep their pinned group and relative rank regardless of changes to `deployed`, `needs_deploy`, or `enabledModIds` (so Deploy/Redeploy/Undeploy, Save & Commit, Revert, and Restore update cards in place without shifting neighboring cards under the cursor).
  - Newly created patches (slugs not in `pinnedOrderRef.current.entries`) are assigned to their live group (typically **Not Deployed**) at the top of that group and recorded in the map.
  - Deleted patches (slugs no longer in `patches`) are naturally absent from the rendered list and pruned from the map.
- Group headings reflect the count of cards currently rendered under that heading (i.e. as of the last sort, plus newly added and minus deleted patches).
- Because `App.tsx:1331` conditionally renders `<PatchBuilderView>` only when `activeTab === "patches"`, switching tabs and returning unmounts/remounts the component and refreshes the sort cleanly.

### 3.3 Auto-Select First Sorted Patch (`PatchBuilderView.tsx:218`)

Update the initial/fallback auto-select `useEffect` so that when `selectedSlug` is `null` or no longer exists in `patches`, it selects `orderedPatches[0].slug` (the first patch in the grouped/sorted display list) rather than raw `patches[0].slug`.

### 3.4 Pending Count Tab Chip (`web/src/App.tsx:1062, 1205`)

Currently `unpublishedPatchCount` counts only `patches.filter((p) => p.needs_deploy).length`, which misses undeployed patches (`deployed === false` has `needs_deploy === false` in `PatchWorkspace.list_patches`).

- Update the count (e.g. `pendingPatchCount`) to:
  ```ts
  patches.filter((p) => !p.deployed || p.needs_deploy).length
  ```
- Keep the badge text as `{pendingPatchCount} pending` and update its `title` tooltip so it accurately describes both undeployed patches and patches with unpublished changes (e.g. `${pendingPatchCount} patch(es) not deployed or with unpublished changes`).

---

## 4. Goals, Non-Goals, & Anti-Goals

- **Goals:** Surface undeployed and dirty patches first; include undeployed patches in the top-bar `N pending` badge; highlight deployed patches missing from the active playset; prevent cards from jumping under the cursor after Deploy/Undeploy; auto-select the top sorted patch.
- **Non-Goals:** Changing `GET /api/patches` ordering on the backend; adding drag-and-drop reordering of patches; persisting manual patch order.
- **Anti-Goals:** Never shift a card out from under the cursor right after Deploy/Undeploy; never render empty group headings; never break existing `PatchBuilderView` dirty-state or entry-selection behavior.

---

## 5. Verification Plan

- **Required prop updates in existing test call sites** (`tsc -b` type-checks `src` including tests per `web/tsconfig.json:19`):
  - `web/src/__tests__/PatchBuilderView.test.tsx:88` (`renderView` helper)
  - `web/src/__tests__/ModRecords.test.tsx:673-692`
  - Check existing `web/src/__tests__/App.test.tsx` assertions that render undeployed `SAMPLE_PATCH` (`App.test.tsx:1353-1365`), since the tab chip will now render `1 pending`.
- **Frontend unit tests (`web/src/__tests__/PatchBuilderView.test.tsx`, `web/src/__tests__/App.test.tsx`):**
  - Verifies group order: Not Deployed → Unpublished Changes → Deployed, not in playset → Deployed, with alphabetical sorting within each group and `getByRole("heading", ...)` count headings (empty groups hidden).
  - Verifies auto-selection picks the first patch in the sorted list rather than raw `patches[0]`.
  - Verifies card order and heading counts stay frozen after Deploy changes `deployed`/`needs_deploy` while mounted, and after Save & Commit flips `needs_deploy` on a deployed patch, and re-sort on remount.
  - Verifies the pin rebuilds when `activePlaysetSlug` settles from `null` to the loaded playset slug (initial load race) and when `activePlaysetSlug` switches to a different playset.
  - Verifies newly created patch appears without scrambling existing pinned cards.
  - Verifies `App.tsx` `N pending` chip counts both `!p.deployed` and `p.needs_deploy` patches.
- **Live layout smoke check (~1280 px viewport):**
  - Open **Patch Builder**, click **Deploy** and then **Undeploy** on a patch card, and confirm the button row (`Deploy`/`Redeploy`, `Undeploy`, `Delete`) does not wrap and no neighboring card shifts vertically.
- **Checks (per `CLAUDE.md`):**
  - `npm run lint --prefix web`
  - `npm test --prefix web`
  - `npm run build --prefix web` (and commit rebuilt `stellaris_codex/static/`)
  - `ruff check stellaris_codex tests` and `pytest`
- **Docs:**
  - Add entry under `## [Unreleased]` in `CHANGELOG.md` and `docs/steam-changenotes.md` (note in PR that `README.md` is not affected).
