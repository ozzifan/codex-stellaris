# Phase 4: React UI, Pick Mode, Inspector Drawer, Toasts, Bundle & Docs

**Goal:** Deliver the full frontend experience for Mod Records & `"Always Load After"` Links (joining server-computed `GET /api/mod-records` in React with zero client-side placement/staleness rules), update documentation (`CHANGELOG.md`, `README.md`, `ARCHITECTURE.md`), rebuild and commit `stellaris_codex/static/`, and verify the full Python + web test/lint/build suite.

**Base Commit:** `c999560` (`feat: add mod-records API router and enforce links across routes`)

---

## Files to Create / Modify

1. **`web/src/api/types.ts`**
   - Add `"pre_enforce_links"` to `SnapshotReason`.
   - Add Mod Records DTOs matching the Phase 3 backend responses:
     - `ModLinkSource = "user" | "steam" | "patch"`
     - `LinkMoveDto`: `{ registry_id: string; mod_name: string; anchor_registry_id: string; anchor_mod_name: string; from_pos: number; to_pos: number }`
     - `LoadAfterLinkDto`: `{ target: string; target_name: string; source: ModLinkSource; quote: string; mod_updated: number | null; target_updated: number | null; mod_updated_changed: boolean; target_updated_changed: boolean; check_again: boolean; in_cycle: boolean }`
     - `LoadBeforeLinkDto`: `{ dependent: string; dependent_name: string; source: ModLinkSource; check_again: boolean; in_cycle: boolean }`
     - `ModRecordDto`: `{ registry_id: string; notes: string; load_after: LoadAfterLinkDto[]; load_before: LoadBeforeLinkDto[]; check_again_count: number; in_cycle: boolean }`
     - `ModRecordsResponse`: `{ records: Record<string, ModRecordDto>; warnings: string[] }`
     - `PairOutcomeDto`: `{ both_enabled: boolean; moved: boolean; total: number; a_wins: number; b_wins_needs_patch: number; other_wins: number; winners_changed: number }`
     - `CreateModLinkResponse extends ModRecordsResponse`: `{ link_moves: LinkMoveDto[]; playset_updated: boolean; pair_outcome: PairOutcomeDto; warning?: string }`
     - `DeleteModLinkResponse extends ModRecordsResponse`: `{ removed: boolean }`
   - Add optional `link_moves?: LinkMoveDto[]` and `link_warnings?: string[]` to `PlaysetDetail`, `CreatePlaysetResponse`, `ApplyPlaysetResponse`, `DeployPatchResponse`, `WhatIfReport`, and `RelativeReorderResponse` (plus `undone_by_link?: boolean` and `undone_by_link_detail?: string | null` on `RelativeReorderResponse`).
   - Add `link_moves?: LinkMoveDto[]` and `link_warnings?: string[]` to `activatePlayset` return type.

2. **`web/src/api/client.ts`**
   - Extend `ApiError` with optional `preview: unknown = null` (or typed `Record<string, unknown> | null`) and populate it from `data.detail.preview` inside `requestJson` when `data.detail` is an object containing `preview`.
   - Add API client methods using `requestJson`:
     - `getModRecords(): Promise<ModRecordsResponse>` (`GET /api/mod-records`)
     - `createModLink(registryId: string, targetRegistryId: string): Promise<CreateModLinkResponse>` (`POST /api/mod-records/links`)
     - `deleteModLink(registryId: string, targetRegistryId: string): Promise<DeleteModLinkResponse>` (`DELETE /api/mod-records/links?registry_id=...&target_registry_id=...`)
     - `markModLinkChecked(registryId: string, targetRegistryId: string): Promise<ModRecordsResponse>` (`POST /api/mod-records/links/mark-checked`)
     - `updateModNotes(registryId: string, notes: string): Promise<ModRecordsResponse>` (`PUT /api/mod-records/notes`)

3. **Create `web/src/utils/modRecords.ts`**
   - Pure display-formatting helpers (zero placement/staleness logic):
     - `formatLinkMovesSummary(linkMoves: LinkMoveDto[] | undefined): string` — returns `""` when empty; `"Moved {mod_name} below {anchor_mod_name} (linked)"` for 1 move; `"Moved {mod_name} below {anchor_mod_name} (+{n} more linked)"` for multiple.
     - `appendLinkMovesSummary(baseMessage: string, linkMoves: LinkMoveDto[] | undefined): string` — appends ` ${summary}` when non-empty.
     - `formatPairOutcomeToast(modName: string, targetName: string, outcome: PairOutcomeDto): string`:
       - If `!outcome.both_enabled`: `"${modName} now always loads after ${targetName}."`
       - Else if `outcome.total === 0`: `"${modName} now always loads after ${targetName} (no conflicts between them)."`
       - Else:
         - Lead: `"${modName} now wins ${outcome.a_wins} of ${outcome.total} conflict(s) with ${targetName}."`
         - If `outcome.b_wins_needs_patch > 0`: append `" ${outcome.b_wins_needs_patch} decided by file name or first-wins rule (need a patch)."`
         - If `outcome.other_wins > 0`: append `" ${outcome.other_wins} won by another mod."`
         - If `outcome.winners_changed === 0`: append `" Link changed no conflict winners."`

4. **`web/src/components/PlaysetHistoryModal.tsx`**
   - Add `pre_enforce_links` to `REASON_BADGE` (`label: "Pre-Link Enforce"`, amber styling matching `pre_reorder_conflict`).

5. **`web/src/App.tsx`**
   - Track `modRecords: Record<string, ModRecordDto>` (`useState({})`), `modRecordWarnings: string[]` (`useState([])`), and `lastWarnedRecordsKeyRef` so warnings surface once per distinct warning list change (never appended to every playset save toast).
   - Keep a single snapshot update helper `applyModRecordsSnapshot(res: ModRecordsResponse)` (no separate `refreshModRecords` GET path, avoiding extra requests and stale-GET overwrite races).
   - In `refreshAll()`, fetch `api.getModRecords()` with error handling that **keeps the previous `modRecords`** on failure and pushes one warning line (`"Mod records unavailable, links not enforced: <detail>"`) through the once-per-change warning channel without failing `refreshAll()`.
   - Update `handleUpdateItems(items, options)` to accept optional `draggedRegistryId?: string`:
     - Capture `const res = await api.updatePlayset(prevPlayset.slug, { items: nextItems });` **before** checking `if (seq !== updateSeqRef.current)`.
     - After checking `seq === updateSeqRef.current` and refreshing:
       - If `res.link_warnings && res.link_warnings.length > 0`, feed them through the once-per-change warning channel.
       - If `res.link_moves && res.link_moves.length > 0`:
         - Check if `options?.draggedRegistryId` matches a `move.registry_id` in `res.link_moves`.
         - **Direct violation:** Show toast `"Kept ${move.mod_name} below ${move.anchor_mod_name} (linked)"` with action:
           - If `modRecords[move.registry_id]?.load_after.length === 1`: **`Remove link`** button calling `api.deleteModLink(move.registry_id, move.anchor_registry_id)`, calling `applyModRecordsSnapshot(res)`, and showing `"Removed link: ${move.mod_name} after ${move.anchor_mod_name}. Drag again to reorder."`
           - Otherwise (2+ links **or** unknown record): **`Manage links`** button calling `setInspectedModId(move.registry_id)` so `ModInspectorDrawer` opens instead.
         - **Indirect upkeep:** Show `formatLinkMovesSummary(res.link_moves)`.
   - Forward `options` in the `LoadOrderView` wrapper: `onUpdateItems={(items, options) => handleUpdateItems(items, options)}`.
   - **Activation & creation toasts:**
     - `handleSelectPlayset`: capture `const res = await api.activatePlayset(slug);`; if `res.link_moves?.length`, toast `Activated "${res.name}". ${formatLinkMovesSummary(res.link_moves)}`.
     - `handleCreatePlayset`: capture `const res = await api.activatePlayset(created.slug);` and append `formatLinkMovesSummary(res.link_moves)` to the existing `"Created playset"` toast.
     - `applyPlayset` handler: append `formatLinkMovesSummary(res.link_moves)` to the existing `"Applied ..."` toast text.
   - Reconciled prop passing:
     - `LoadOrderView`: `modRecords={modRecords}`, `onModRecordsChanged={applyModRecordsSnapshot}`, `onRefreshAll={refreshAllVoid}`.
     - `ModInspectorDrawer`: `allMods={mods}`, `modRecord={inspectedModId ? (modRecords[inspectedModId] ?? null) : null}`, `onModRecordsChanged={applyModRecordsSnapshot}`, `onRefreshAll={refreshAllVoid}`.

6. **`web/src/components/ModContextMenu.tsx`**
   - Add optional props `onPickLoadAfter?: () => void` and `onPickLoadBefore?: () => void`.
   - Render `"Always load after..."` and `"Always load before..."` menu items (using `Link2` icon from `lucide-react`) when provided.

7. **`web/src/views/LoadOrderView.tsx`**
   - Props: `modRecords?: Record<string, ModRecordDto>`, `onModRecordsChanged?: (res: ModRecordsResponse) => void`, `onRefreshAll?: () => Promise<void> | void`, and `onUpdateItems: (items: PlaysetItemDto[], options?: { draggedRegistryId?: string }) => Promise<void>`.
   - Pass `{ draggedRegistryId }` from row drag-and-drop, arrow up/down, move-to-top/bottom, move-to-position, and move-to-separator calls.
   - **Pick mode state:** `pickLinkMode: { sourceRegistryId: string; direction: "after" | "before" } | null` and **`linking: boolean` in-flight guard**.
     - Compact row button (`Link2`, `title="Always load after..."`) on mod row action strip entering `{ sourceRegistryId: regId, direction: "after" }`.
     - Wire `ModContextMenu` `"Always load after..."` and `"Always load before..."`.
     - Sticky top banner when `pickLinkMode !== null`:
       - `after`: `"Click the mod that ${sourceName} should always load after. Press Esc to cancel."`
       - `before`: `"Click the mod that ${sourceName} should always load before. Press Esc to cancel."`
       - Shows `"Saving link..."` and disables **Cancel** while `linking` is `true`.
     - `Escape` key clears `pickLinkMode` (only when `!linking` and no context menu is open—avoid racing sibling `window` listeners by checking `!activeContextMenu`); playset slug change clears `pickLinkMode`.
     - Clicking any other mod row while picking (ignored when `linking` is `true`): sets `linking = true`, submits `api.createModLink(a, b)` (`after`: `source, clicked`; `before`: `clicked, source`), calls `onModRecordsChanged?.(res)`, awaits `onRefreshAll?.()` if `res.playset_updated`, clears `pickLinkMode`, and shows `formatPairOutcomeToast(...)` (plus `res.warning` if present).
     - Clicking `sourceRegistryId` row itself is a no-op (row dimmed/styled unselectable).
     - On API error (e.g., HTTP 409 cycle), show `err.detail` in an error toast and clear `pickLinkMode` in `finally` (`setLinking(false)`).
   - **Plain row link badge (single management surface):**
     - When `modRecords?.[regId]?.load_after.length > 0`, render a compact pill badge (`After ${firstTargetName}` or `After ${count} mods`), amber when `record.check_again_count > 0 || record.in_cycle`.
     - Clicking the badge (`e.stopPropagation()`) calls `onInspectMod(regId)`—opening `ModInspectorDrawer` directly.
   - **Create-and-load link summary:** Where `PlaysetCompareModal`'s `onActivatedPlayset` handler displays `"Created and loaded ..."`, append `formatLinkMovesSummary(created.link_moves)`.

8. **`web/src/components/ModInspectorDrawer.tsx`**
   - Props: `allMods?: ModSummary[]`, `modRecord?: ModRecordDto | null`, `onModRecordsChanged?: (res: ModRecordsResponse) => void`, `onRefreshAll?: () => Promise<void> | void`.
   - **Render the editable Mod Record section ABOVE the `{!mod ? (...) : (...)}` branch**, so records/notes of uninstalled mods remain editable/clearable.
   - **Notes draft sync rule:** Track `lastSyncedNotesRef` per `registryId`. Reset `draftNotes` only when `registryId` changes OR when the incoming server `modRecord?.notes ?? ""` differs from `lastSyncedNotesRef.current` (so sibling `Mark checked` / `Remove` / `Add link` actions never wipe unsaved edits).
   - **Always loads after (`load_after`):** Target name, source chip (`user` / `patch` / `steam`), amber **`Updated — check again`** badge + **`Mark checked`** button when `link.check_again` is true, cycle warning badge when `link.in_cycle` is true, and **Remove** button (`deleteModLink`).
   - **Loaded before (`load_before`):** Reverse list showing dependent mods with source/warning chips and a **Remove** button (`deleteModLink(dep.dependent, registryId)`).
   - **Inline searchable mod picker:** Search input + `<select>` of installed mods (excluding self and already-linked targets) with **`Add link`** button calling `createModLink(registryId, targetId)`, updating records via `onModRecordsChanged?.(res)`, **awaiting `onRefreshAll?.()` when `res.playset_updated` is true**, and showing the pairwise outcome toast via `onNotify`.
   - **Notes:** `<textarea maxLength={10000}>` with **`Save Notes`** button calling `updateModNotes(registryId, draftNotes)`.
   - Show inline error message if any record mutation fails (403/409/503/400).

9. **`web/src/components/conflicts/ReorderPreviewModal.tsx`**
   - When `preview.undone_by_link` is `true`, display an amber callout with `preview.undone_by_link_detail` and disable **Apply Reorder**.
   - When `preview.undone_by_link` is `false` and `(preview.link_moves?.length ?? 0) > 0`, display an info note listing the linked mod(s) that will move along.
   - In `handleApply`'s HTTP 409 handler: branch on `(err.preview as { undone_by_link?: boolean } | null)?.undone_by_link === true` (structured field, no prose substring matching) — display `err.detail` directly in `applyError` and disable **Apply Reorder** instead of overwriting it with `"The load order changed since this preview..."`.

10. **`web/src/views/ValidateView.tsx`**
    - In the What-If simulation results panel, when `(whatIfReport.link_moves?.length ?? 0) > 0`, display a compact info note listing the linked mod(s) moved automatically in the simulation.

11. **`web/src/views/PatchBuilderView.tsx`**
    - In `handleDeploy`, append `formatLinkMovesSummary(res.link_moves)` to the existing `"Deployed ..."` toast text via `appendLinkMovesSummary`.

12. **Documentation & Bundle**
    - `CHANGELOG.md`: add entry under `## [Unreleased]`.
    - `README.md`: document `mod_records.json` / `mod_records.json.lock` under `--data-root`, summarize `"Always Load After"` links, and add `mod_records.py` to the `playsets/` line in the architecture tree (`README.md:197`).
    - `ARCHITECTURE.md`: note `stellaris_codex/playsets/mod_records.py` and `stellaris_codex/api/routers/mod_records.py`.
    - Rebuild `stellaris_codex/static/` via `npm run build` in `web/`.

13. **Required Backend Test Tightening (`tests/test_mod_records_api.py`)**
    - Freeze `_utc_now_iso` in `stellaris_codex.api.routers.mod_records` during the `updated_at` test so the assertion checks a **strict** change (`!= old_updated_at`).
    - Fix the `"B wins tech_x (FIOS)"` comment to `"B wins trait_x (FIOS)"`.

14. **Frontend Tests (`web/src/__tests__/`)**
    - `client.test.ts`: verify method, URL (encoding `/` in query string for `deleteModLink`), body, and `X-Codex-Request` header for all 5 new mod-records methods, plus `ApiError.preview` extraction on 409.
    - `LoadOrderView`: pick mode (`after` row button & context menu, `before` context menu), in-flight `linking` guard, source-row no-op, pick-mode error toast, playset-switch clear, `Escape` while context menu is open (closes menu without canceling pick mode), plain link badge click opens inspector, pairwise outcome toast formatting.
    - `App.test.tsx`: direct drag violation forwards `draggedRegistryId` through `onUpdateItems`, shows **`Remove link`** for 1 link (verifying args + follow-up toast) and **`Manage links`** for 2+ links or unknown record (opening drawer); indirect move shows `"Moved A below B (linked)"`; superseded update (`seq` mismatch) does not toast; `handleSelectPlayset` and `handleCreatePlayset` surface `link_moves`; `getModRecords` 503 preserves previous records and warns once per distinct warning list.
    - `ModInspectorDrawer`: editable section renders even when `!mod` (uninstalled mod); notes draft survives sibling `Mark checked` / `Remove` / `Add link`; `load_after` / `load_before` rendering; `check_again` + **`Mark checked`**; inline picker calls `onRefreshAll` when `playset_updated: true`; failed mutation displays inline error.
    - `ReorderPreviewModal`: disables Apply on `undone_by_link`, distinguishes link-refused 409 via `err.preview?.undone_by_link`, lists `link_moves`.
    - `ValidateView`: What-If displays `link_moves` info note when non-empty.
    - `PatchBuilderView` & `PlaysetCompareModal`: append `link_moves` summary to deploy / create-and-load toasts.
    - `PlaysetHistoryModal`: renders `pre_enforce_links` badge label.

---

## Verification

1. Run `npm test`, `npm run lint`, and `npm run build` in `web/`.
2. Run `pytest` (full Python suite) and `ruff check stellaris_codex tests`.
3. Verify `git status` shows only intended changes (and rebuilt `stellaris_codex/static/` is committed cleanly).
