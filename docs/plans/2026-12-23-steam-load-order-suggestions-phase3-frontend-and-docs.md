# Phase 3: React UI, Tip Chips, Inspector Drawer, Tests, Bundle & Docs

**Goal:** Wire Steam description load-order suggestions into React (compact `N tip(s)` chip on `LoadOrderView` rows for actionable suggestions only, plus **Suggested Links**, **Conflicting Suggestions**, and read-only **Load-Order Advice** inside `ModInspectorDrawer`), keep `GET /api/mod-records/suggestions` out of `refreshAll()` with a single `suggestionsReqSeqRef` latest-wins guard, wire background-Reindex readiness transitions cleanly through `ReadinessGate`, update docs (`CHANGELOG.md`, `README.md`, `ARCHITECTURE.md`), rebuild `stellaris_codex/static/`, and verify all Python + web suites.

**Base Commit:** `f8865d4` (`feat: add suggestions and dismiss API routes and fix reorder undone_by_link`)

---

## Files to Modify

1. **`web/src/api/types.ts`**
   - Add DTOs matching Phase 2 backend responses:
     - `SteamLinkSuggestionDto`: `{ mod_registry_id: string; mod_name: string; target_registry_id: string; target_name: string; source_mod_id: string; source_mod_name: string; quote: string; kind: "olist" | "sentence"; conflict_cycle?: string[]; conflict_cycle_names?: string[] }`
     - `SteamAdviceItemDto`: `{ source_mod_id: string; source_mod_name: string; quote: string }`
     - `ModSuggestionsBundleDto`: `{ registry_id: string; suggestions: SteamLinkSuggestionDto[]; conflicts: SteamLinkSuggestionDto[]; advice: SteamAdviceItemDto[]; suggestion_count: number }`
     - `ModSuggestionsResponse`: `{ mods: Record<string, ModSuggestionsBundleDto>; total_suggestions: number; warnings: string[] }`

2. **`web/src/api/client.ts`**
   - Extend `createModLink(registryId: string, targetRegistryId: string, options?: { source?: "user" | "steam"; quote?: string }): Promise<CreateModLinkResponse>` (sending `source` / `quote` in JSON body when provided; omitting them keeps PR 1 callers unchanged).
   - Add:
     - `getModSuggestions(): Promise<ModSuggestionsResponse>` (`GET /api/mod-records/suggestions`)
     - `dismissModSuggestion(registryId: string, targetRegistryId: string): Promise<ModRecordsResponse>` (`POST /api/mod-records/suggestions/dismiss`)

3. **`web/src/App.tsx`**
   - **Background Reindex readiness hook (`ReadinessGate`):** Track `prevReadyRef` inside `ReadinessGate` (or bump a `readyEpoch` / pass `onBecameReady` callback prop) so when `isReady` transitions from `false` back to `true` after a background reindex (`api.reindex` returning `indexing.state === "indexing"` followed by `getStatus` returning `"ready"`), `MainApp` triggers `refreshAll()` and `fetchModSuggestions()` (alternatively remounting `MainApp` via a `readyEpoch` key when `isReady` re-enters `true` after having been `false`).
   - Inside `MainApp`:
     - Add state: `const [modSuggestions, setModSuggestions] = useState<Record<string, ModSuggestionsBundleDto>>({});`
     - Add `const suggestionsReqSeqRef = useRef(0);`
     - Add `fetchModSuggestions`:
       ```ts
       const fetchModSuggestions = useCallback(async () => {
         const seq = ++suggestionsReqSeqRef.current;
         try {
           const res = await api.getModSuggestions();
           if (seq !== suggestionsReqSeqRef.current) return;
           setModSuggestions(res.mods);
           if (res.warnings.length > 0) surfaceModRecordWarnings(res.warnings);
         } catch (err) {
           // Non-blocking: preserve previous modSuggestions on 503 or transient errors.
           console.warn("Failed to fetch Steam load-order suggestions:", err);
         }
       }, [surfaceModRecordWarnings]);
       ```
     - **NEVER call `fetchModSuggestions()` or `api.getModSuggestions()` inside `refreshAll()`** (`refreshAll()` runs after every drag/toggle).
     - Add **one unified `handleModRecordsChanged(res: ModRecordsResponse)`** helper:
       ```ts
       const handleModRecordsChanged = useCallback(
         (res: ModRecordsResponse) => {
           applyModRecordsSnapshot(res);
           void fetchModSuggestions();
         },
         [applyModRecordsSnapshot, fetchModSuggestions],
       );
       ```
     - Call `void fetchModSuggestions()` **only** at:
       1. Mount effect beside `void refreshAll()` (`MainApp` only mounts once `ReadinessGate` reports ready — no extra startup ref needed),
       2. Inside `handleRefreshSteam` (after `refreshAll()`),
       3. Inside `handleSyncWorkshop` (after `refreshAll()`),
       4. When background Reindex transitions `ReadinessGate` back to ready (plus sync fallback inside `handleReindex` if `res?.indexing?.state !== "indexing"`),
       5. Inside `handleModRecordsChanged(res)` — passed as `onModRecordsChanged` to `LoadOrderView`, `ModInspectorDrawer`, and called inside the toast **`Remove link`** action (replacing `applyModRecordsSnapshot(delRes)` at `App.tsx:695`).
     - Pass props:
       - `LoadOrderView`: `modSuggestions={modSuggestions}`, `onModRecordsChanged={handleModRecordsChanged}`
       - `ModInspectorDrawer`: `modSuggestions={inspectedModId ? (modSuggestions[inspectedModId] ?? null) : null}`, `onModRecordsChanged={handleModRecordsChanged}`

4. **`web/src/views/LoadOrderView.tsx`**
   - Add optional prop `modSuggestions?: Record<string, ModSuggestionsBundleDto>`.
   - On any mod row where `(modSuggestions?.[regId]?.suggestion_count ?? 0) > 0`, render a compact sky-tinted pill chip (`${count} tip` / `${count} tips`, with `Lightbulb` icon from `lucide-react` — fallback `Sparkles`), `title="Steam description load-order suggestion(s) — click to review"`.
   - Clicking the chip (`e.stopPropagation()`) calls `onInspectMod(regId)` to open `ModInspectorDrawer`.
   - Do **not** render the chip for rows that only have `conflicts` or `advice` (`suggestion_count === 0`).
   - No bulk Accept button and no automatic moves.

5. **`web/src/components/ModInspectorDrawer.tsx`**
   - Add optional prop `modSuggestions?: ModSuggestionsBundleDto | null`.
   - Inside the editable **Mod Record** section (above the `!mod` ternary, below **Loaded before** and above **Notes**), render when any of `suggestions`, `conflicts`, or `advice` is non-empty:
     1. **Suggested Links (`modSuggestions.suggestions`):**
        - Card per suggestion showing:
          - `"Always load after {s.target_name}"` + muted attribution `"from {s.source_mod_name}'s Steam description"`.
          - Plain-text blockquote (`{s.quote}`, never `dangerouslySetInnerHTML`).
          - **Accept** button: calls `api.createModLink(s.mod_registry_id, s.target_registry_id, { source: "steam", quote: s.quote })`, calls `onModRecordsChanged?.(res)`, awaits `onRefreshAll?.()` when `res.playset_updated` is true, and notifies using the PR 1 toast format **including `res.warning`**:
            `const baseToast = formatPairOutcomeToast(s.mod_name, s.target_name, res.pair_outcome);`
            `onNotify?.("ok", res.warning ? `${baseToast} (${res.warning})` : baseToast);`
          - **Reject** button: calls `api.dismissModSuggestion(s.mod_registry_id, s.target_registry_id)` and calls `onModRecordsChanged?.(res)`.
          - Disable buttons while a mutation is in flight (`recordBusy`); show any error in the drawer's existing inline `recordError` slot without calling `onModRecordsChanged`.
     2. **Conflicting Suggestions (`modSuggestions.conflicts`):**
        - Amber card showing `"Conflicts with existing links: {(c.conflict_cycle_names ?? c.conflict_cycle ?? []).join(' → ')}"`, plain-text blockquote (`{c.quote}`), **no Accept button**, and a **Dismiss** button calling `api.dismissModSuggestion(c.mod_registry_id, c.target_registry_id)` + `onModRecordsChanged?.(res)`.
     3. **Load-Order Advice (`modSuggestions.advice`):**
        - Muted read-only list showing `{a.quote}` (plain text, attributed to `{a.source_mod_name}`), with **no** Accept or Reject button.

6. **Documentation & Bundle**
   - `CHANGELOG.md`: add entry under `## [Unreleased]` summarizing Steam description load-order suggestions (`GET /api/mod-records/suggestions`, `POST /api/mod-records/suggestions/dismiss`, `source`/`quote` on link creation, UI chips & drawer cards) and the `reorder_playset_relative` `undone_by_link` relative-order fix.
   - `README.md`: mention Steam description load-order suggestions in the Mod Records / Load-After Links feature summary and add `steam_suggestions.py` to the `playsets/` line in the architecture tree.
   - `ARCHITECTURE.md`: note `stellaris_codex/playsets/steam_suggestions.py` and the two new `/api/mod-records/suggestions*` endpoints.
   - Rebuild `stellaris_codex/static/` via `npm run build` in `web/`.

7. **Small Optional Backend Test Cleanup (from Phase 2 review minors)**
   - In `tests/test_mod_records_api.py`: clean up the draft `Wait:` comment around line 1515 and assert `status_code == 200` on intermediate setup calls.

8. **Frontend Tests (`web/src/__tests__/`)**
   - Update existing `api` mock factories in `App.test.tsx` and `ModRecords.test.tsx` with `getModSuggestions`, `dismissModSuggestion`, and `refreshSteam` (where needed).
   - `client.test.ts`: test `getModSuggestions`, `dismissModSuggestion`, and `createModLink` with `{ source: "steam", quote }` (and default omitting them).
   - `App.test.tsx`:
     - Verify `getModSuggestions` IS called on initial load, after `Refresh Steam`, after `Sync Workshop`, after **background Reindex** (`api.reindex` resolving `indexing.state: "indexing"`, then `getStatus` resolving `"ready"`), and inside `handleModRecordsChanged` (including toast **`Remove link`**).
     - Verify `getModSuggestions` is **NOT** called by `handleUpdateItems` / drag reorder.
     - Verify latest-wins `suggestionsReqSeqRef` guard (older slow response does not overwrite newer response).
     - Verify `getModSuggestions` rejecting **after** an earlier success preserves previous suggestions/chip and shows no error toast.
   - `ModRecords.test.tsx`:
     - `LoadOrderView` renders `1 tip` / `2 tips` chip when `suggestion_count > 0`, hides chip when only `advice`/`conflicts` exist, and clicking opens `ModInspectorDrawer`.
     - `ModInspectorDrawer` renders Suggested Links (Accept calls `createModLink` with `{ source: "steam", quote }`, refreshes when `playset_updated: true`, includes `res.warning` in toast when present; Reject calls `dismissModSuggestion` and `onModRecordsChanged`), Conflicting Suggestions (no Accept button, displays cycle path, Dismiss works), and read-only Advice (no buttons, HTML-like `<script>alert(1)</script>` rendered as escaped plain text).
     - Failure paths: `createModLink` and `dismissModSuggestion` rejecting with `ApiError(409/404/503)` display inline `recordError`, do **not** call `onModRecordsChanged`, and re-enable buttons.

---

## Verification

1. In `web/`: `npm test && npm run lint && npm run build`.
2. Repo root: `ruff check stellaris_codex tests` and `pytest tests/test_steam_suggestions.py tests/test_mod_records.py tests/test_mod_records_api.py tests/test_api.py -q` (noting if Stellaris is running on the host for `/apply`/`/deploy`).
3. Confirm `extract_steam_suggestions` real-cache parse timing is recorded in the final summary/PR notes (`~117 ms` measured in Phase 1 on 270 cached items: 55 mods with bundles, 26 suggestions, 0 conflicts, 37 advice; re-run only if `steam_suggestions.py` changes).
4. Confirm `stellaris_codex/static/` is rebuilt and committed cleanly, and `.planning/` is not staged.
