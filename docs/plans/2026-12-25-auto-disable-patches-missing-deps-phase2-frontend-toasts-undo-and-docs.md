# Auto-Disable Patches When Tracked Source Mods Are Missing — Phase 2 Implementation Plan

**Spec:** `docs/specs/2026-12-25-auto-disable-patches-missing-deps-design.md`  
**Phase:** 2 of 2 (`frontend-toasts-undo-and-docs`)  
**Scope:** Frontend types/client, `"warn"` toast kind & single-slot composition, explicit re-enable tracking, Undo restoring both mod and patch, `auto_disable_seq` dedupe, tests, rebuilt `stellaris_codex/static/`, and documentation (`CHANGELOG.md`, `docs/steam-changenotes.md`, `README.md`).

---

## Files to Modify

1. `stellaris_codex/api/schemas.py`, `stellaris_codex/api/state.py`, `stellaris_codex/api/routers/playsets.py`, `tests/test_auto_disable_patches.py` — small addition of `auto_disable_at: str | None = None` on the latched event, `StatusResponse`, and `SyncWorkshopResponse` so reload dedupe is keyed on a unique UTC timestamp (never colliding with `seq = 1` after a server restart).
2. `web/src/api/types.ts` — add `AutoDisabledPatchDto`; add optional `auto_disabled_patches?`, `auto_disable_seq?`, and `auto_disable_at?` fields.
3. `web/src/api/client.ts` — accept optional `explicitly_enabled_patch_ids?: string[]` in `api.updatePlayset`.
4. `web/src/App.tsx` — add `"warn"` toast kind & amber styling, deterministic `formatAutoDisabledPatchesWarning` helper, `pendingAutoDisabledPatchIdsRef`, explicit re-enable detection against last server-confirmed patch items, single-slot toast composition across callers (including `PatchBuilderView` deploy/undeploy/delete via `refreshAll`), Undo patch restoration, and `localStorage`-persisted `auto_disable_at` dedupe placed after the `last_workshop_sync` effect.
5. `web/src/views/PatchBuilderView.tsx` — widen `onToast` kind to `"ok" | "err" | "warn"` and compose deploy/undeploy/delete toasts with any `auto_disabled_patches` returned by `onRefresh`.
6. `web/src/__tests__/App.test.tsx` — add tests for all frontend behaviors from Spec §5.
7. `stellaris_codex/static/` — rebuilt via `npm run build --prefix web`.
8. `CHANGELOG.md`, `docs/steam-changenotes.md`, `README.md`.

---

## Step 0: Add `auto_disable_at` to Backend Latch & Schemas

1. In `stellaris_codex/api/state.py`:
   - Change `self._auto_disable_event` to `tuple[int, str | None, list[dict[str, Any]]] = (0, None, [])`.
   - In `_maybe_auto_disable_missing_dep_patches`, capture `ts = _utc_now_iso()` and store `(prev_seq + 1, ts, dicts)`.
   - In `status_payload()`, unpack `auto_disable_seq, auto_disable_at, auto_disabled_patches = self._auto_disable_event` inside the locked block and emit `"auto_disable_at": auto_disable_at`.
2. In `stellaris_codex/api/schemas.py`: add `auto_disable_at: str | None = None` to `StatusResponse` and `SyncWorkshopResponse`.
3. In `stellaris_codex/api/routers/playsets.py` (`sync_workshop`): unpack the 3-tuple and emit `"auto_disable_at": post_at if post_seq > pre_seq else None`.
4. Update tuple unpacks/assertions in `tests/test_auto_disable_patches.py` and verify `auto_disable_at` is set when `seq` advances and `None` on a no-op sync.

---

## Step 1: Update `web/src/api/types.ts` and `web/src/api/client.ts`

1. In `web/src/api/types.ts`, add:
   ```ts
   export interface AutoDisabledPatchDto {
     slug: string;
     name: string;
     registry_id: string;
     missing_source_ids: string[];
     missing_source_names: string[];
     active_source_ids: string[];
     active_source_names: string[];
   }
   ```
2. Add optional fields (keeping existing test mocks valid):
   - `StatusResponse`: `auto_disabled_patches?: AutoDisabledPatchDto[];`, `auto_disable_seq?: number;`, `auto_disable_at?: string | null;`
   - `PlaysetDetail`: `auto_disabled_patches?: AutoDisabledPatchDto[];`
   - `SyncWorkshopResponse`: `auto_disabled_patches?: AutoDisabledPatchDto[];`, `auto_disable_seq?: number;`, `auto_disable_at?: string | null;`
3. In `web/src/api/client.ts` (`updatePlayset`), widen payload type to:
   ```ts
   payload: {
     name?: string;
     items?: PlaysetItemDto[];
     explicitly_enabled_patch_ids?: string[];
   }
   ```

---

## Step 2: Add Toast `"warn"` Kind & Warning Formatter in `web/src/App.tsx`

1. Extend `toast` state type (line `298`) and `showToast` signature (line `371`):
   `kind: "ok" | "err" | "warn"`.
2. In the toast banner JSX (`App.tsx:1106-1117`):
   - `"ok"`: existing emerald classes + `CheckCircle2`
   - `"warn"`: `border-amber-500/40 bg-amber-950/50 text-amber-200` + `AlertTriangle` (or `AlertCircle` with `text-amber-400`)
   - `"err"`: existing rose classes + `AlertCircle`
3. Add a pure formatter helper `formatAutoDisabledPatchesWarning(patches: AutoDisabledPatchDto[]): string`:
   - If `patches.length === 1`:
     - Let `p = patches[0]`.
     - If `p.active_source_names.length > 0`:
       `Disabled patch "${p.name}" (missing: ${p.missing_source_names.join(", ")}). Warning: it still has active dependencies (${p.active_source_names.join(", ")}).`
     - Else:
       `Disabled patch "${p.name}" (missing source mod: ${p.missing_source_names.join(", ")}).`
   - If `patches.length >= 2`:
     - Name the first **2** patches: `const head = patches.slice(0, 2).map((p) => \`"${p.name}"\`).join(", ");`
     - Let `rest = patches.length - 2;`
     - `const label = rest > 0 ? \`${head}, and ${rest} more\` : head;`
     - Base: `Disabled ${patches.length} patches (${label}) due to missing source mods.`
     - If `patches.some((p) => p.active_source_names.length > 0)`, append ` Warning: some still have active dependencies.`
   - Note: Export or keep local in `App.tsx` (tested directly through `App` renders).

---

## Step 3: Explicit Re-enable Tracking, Concurrent Echo Guard, & Single-Slot Toast Composition (`web/src/App.tsx`)

1. Add refs and `localStorage` helpers matching `codex.announcedWorkshopSync` (`App.tsx:80-82`):
   - `ANNOUNCED_AUTO_DISABLE_STORAGE_KEY = "codex.announcedAutoDisableAt"` with `readAnnouncedAutoDisableAt()` / `rememberAnnouncedAutoDisableAt(ts: string)` wrapped in `try/catch`.
   - `const pendingAutoDisabledPatchIdsRef = useRef<Set<string>>(new Set());`
   - `const lastNotifiedAutoDisableAtRef = useRef<string | null>(null);`
   - `const serverConfirmedEnabledPatchIdsRef = useRef<Set<string>>(new Set());` (updated inside `refreshAll()` whenever the server playset is loaded, tracking enabled items matching `/^mod\/codex_patch_[^/]+\.mod$/i`, and clearing `pendingAutoDisabledPatchIdsRef.current` at the same place so a failed follow-up refresh never leaves IDs permanently stuck).

2. In `handleUpdateItems` (lines `770-850`):
   - Extend signature with optional `explicitlyEnabledPatchIds?: string[]` and `deferAutoDisableToast?: boolean` in `options`.
   - Extend return type `DisableModResult` with `autoDisabledPatches?: AutoDisabledPatchDto[]`.
   - Compute `explicitReEnabled`:
     - Start with `options?.explicitlyEnabledPatchIds ?? []`.
     - If not explicitly provided (e.g. direct checkbox toggle from `LoadOrderView`), diff `items` against `serverConfirmedEnabledPatchIdsRef.current`: any patch `registry_id` that is enabled in `items` and was **not** enabled in `serverConfirmedEnabledPatchIdsRef.current` (and is **not** in `pendingAutoDisabledPatchIdsRef.current`) is an explicit user re-enable.
   - Force any item whose `registry_id` is in `pendingDisabledIdsRef.current` **or** `pendingAutoDisabledPatchIdsRef.current` (unless in `options?.explicitlyEnabledPatchIds`) to `enabled: false` before optimistic update and API call.
   - Include `explicitly_enabled_patch_ids` in `api.updatePlayset(prevPlayset.slug, ...)` when non-empty.
   - **Before** the `if (seq !== updateSeqRef.current)` early return:
     - If `res.auto_disabled_patches && res.auto_disabled_patches.length > 0`, add their `registry_id`s to `pendingAutoDisabledPatchIdsRef.current`.
   - Inside `refreshAll()`, when the refreshed server playset is loaded, update `serverConfirmedEnabledPatchIdsRef.current` and clear `pendingAutoDisabledPatchIdsRef.current`.
   - When `res.auto_disabled_patches` is non-empty and `!options?.deferAutoDisableToast`, show `showToast("warn", formatAutoDisabledPatchesWarning(res.auto_disabled_patches))` (composing with any `link_moves` toast).
   - Attach `autoDisabledPatches: res.auto_disabled_patches ?? []` on **both** the normal return and the baseline-failure return (`if (options?.requireBaselineOk && !refreshed.baselineOk)`), still surfacing the warning when non-empty.
   - Return `{ ok: true, autoDisabledPatches: res.auto_disabled_patches ?? [] }`.

3. In `handleDisableMod` (`App.tsx:900-950`):
   - Pass `{ deferAutoDisableToast: true }` (via `handleUpdateItems` options).
   - Capture `const autoDisabled = res.autoDisabledPatches ?? [];` and `const autoDisabledIds = autoDisabled.map((p) => p.registry_id);`.
   - Compose **one** toast keeping the **Undo** button:
     - If `autoDisabled.length > 0`: `showToast("warn", \`Disabled "${modName}" in "${current.name}". ${formatAutoDisabledPatchesWarning(autoDisabled)}\`, { label: "Undo", ... })`.
     - Else: existing `showToast("ok", \`Disabled "${modName}" in "${current.name}".\`, { label: "Undo", ... })`.
   - Inside the **Undo** `onClick`:
     - Re-enable both `registryId` AND every ID in `autoDisabledIds`.
     - Pass `{ explicitlyEnabledPatchIds: autoDisabledIds }` to `handleUpdateItems` so the server respects restoring the patch even if another dependency is still missing.

4. In `handleApplySimulatedOrder` (`App.tsx:1000-1006`):
   - Pass `{ deferAutoDisableToast: true }` and compose one `"warn"` toast if `res.autoDisabledPatches?.length > 0`, else the existing `"ok"` toast.

5. In `handleSyncWorkshop` (`App.tsx:1023-1054`):
   - If `res.auto_disable_at && res.auto_disable_at !== lastNotifiedAutoDisableAtRef.current && (res.auto_disabled_patches?.length ?? 0) > 0`:
     - Update `lastNotifiedAutoDisableAtRef.current = res.auto_disable_at` and call `rememberAnnouncedAutoDisableAt(res.auto_disable_at)`.
     - Compose one `"warn"` toast appending `formatAutoDisabledPatchesWarning(res.auto_disabled_patches!)` to the sync summary message.
   - Else keep the existing `"ok"` sync toast.

6. Status-poll dedupe effect in `App.tsx`, placed **after** the `last_workshop_sync` effect (`App.tsx:581`) so the warning is never overwritten by the startup Workshop sync toast:
   ```ts
   useEffect(() => {
     const at = status?.auto_disable_at;
     const disabled = status?.auto_disabled_patches ?? [];
     if (!at || disabled.length === 0) return;
     if (lastNotifiedAutoDisableAtRef.current === at) return;
     if (readAnnouncedAutoDisableAt() === at) {
       lastNotifiedAutoDisableAtRef.current = at;
       return;
     }
     void (async () => {
       const refreshed = await refreshAll();
       if (!refreshed.ok) return;
       lastNotifiedAutoDisableAtRef.current = at;
       rememberAnnouncedAutoDisableAt(at);
       showToast("warn", formatAutoDisabledPatchesWarning(disabled));
     })();
   }, [status?.auto_disable_at, status?.auto_disabled_patches, refreshAll, showToast]);
   ```
   (Advancing `lastNotifiedAutoDisableAtRef` and `localStorage` only after `refreshAll()` resolves cleanly prevents dropping the warning if the refresh fails.)

7. **`PatchBuilderView` deploy/undeploy/delete toast composition (`web/src/views/PatchBuilderView.tsx`):**
   - Widen `PatchBuilderViewProps.onToast` to `(kind: "ok" | "err" | "warn", text: string) => void`.
   - Have `refreshAll` (and a wrapper passed as `onRefresh` to `PatchBuilderView`) return `{ ok: boolean; autoDisabledPatches?: AutoDisabledPatchDto[] }` (keeping callers expecting `Promise<void>` working cleanly via a typed optional return or reading `status.auto_disable_at` returned by `refreshAll`).
   - In `handleDeploy`, `handleUndeploy`, and `handleDeletePatch` (when undeployed), if the refresh returned newly announced `autoDisabledPatches`, mark `auto_disable_at` announced and show a single `"warn"` toast appending `formatAutoDisabledPatchesWarning(autoDisabled)` instead of overwriting the warning with `"ok"`.

---

## Step 4: Frontend Tests in `web/src/__tests__/App.test.tsx`

Add tests covering:
1. Simple auto-disable on inline **Disable** shows a single amber `"warn"` toast (`Disabled "..."` + `Disabled patch "My Patch" (missing source mod: ...).`) with an **Undo** button (not overwritten by `"ok"`).
2. Combo-patch auto-disable includes `Warning: it still has active dependencies (...)`.
3. Truncation with 3 auto-disabled patches names the first 2 + `and 1 more` and notes remaining active dependencies when any item has `active_source_names.length > 0`.
4. Inline **Disable** → toast **Undo** re-enables both the disabled mod and the auto-disabled patch, passing `explicitly_enabled_patch_ids` to `api.updatePlayset`.
5. **Snapshot Undo ("Undo / Toggle Last"):** Restoring the latest snapshot re-enables both the mod and the auto-disabled patch in Load Order.
6. **Stale echo & explicit re-enable intent:**
   - (a) After a stale first response lands while a second save is in flight, a third save's payload has the patch `enabled: false` and no `explicitly_enabled_patch_ids`.
   - (b) The echoing second save's payload has no `explicitly_enabled_patch_ids`.
   - (c) A checkbox re-enable of an auto-disabled patch sends `explicitly_enabled_patch_ids: [<id>]`, and an unrelated save afterward does not.
7. **Background Re-index completion & reload dedupe:**
   - `status.auto_disable_at` advancing with `auto_disabled_patches` shows the `"warn"` toast and renders the Load Order patch checkbox unchecked.
   - Showing a different toast and updating status with the same `auto_disable_at` does not replace the toast.
   - Mounting a fresh `<App />` with `codex.announcedAutoDisableAt` already set in `localStorage` stays quiet (no stale repeat warning on reload).
8. `handleSyncWorkshop` shows a single `"warn"` toast when `res.auto_disable_at` advances with `res.auto_disabled_patches` and does not duplicate the toast on subsequent status polls with the same `auto_disable_at`.
9. **Patch Builder post-deploy toast:** Deploying a patch whose source mod is missing shows a single `"warn"` toast containing the deployment text and the auto-disable warning (not overwritten by `"ok"`).

---

## Step 5: Docs & Static Bundle

1. **`CHANGELOG.md`:** Add entry under `## [Unreleased]` → `### Added` (or `### Changed`) describing auto-disabling active Codex patches when any tracked non-vanilla source mod is disabled, removed, or uninstalled, warning about remaining active dependencies on combo patches, and preserving Undo.
2. **`docs/steam-changenotes.md`:** Add a matching plain-ASCII Steam note under `## [Unreleased]`.
3. **`README.md`:** Briefly note automatic patch disabling on missing tracked source mods under the Patch Builder / Load Order section.
4. Rebuild `stellaris_codex/static/` via `npm run build --prefix web` and commit.

---

## Step 6: Verification

Run all checks required by `CLAUDE.md`:
- `npm run lint --prefix web`
- `npm test --prefix web`
- `npm run build --prefix web`
- `ruff check stellaris_codex tests`
- `pytest`

Live manual smoke check:
- Unsubscribe a patch's source mod in Steam, run **Sync Workshop**, confirm the amber toast names the mod (not raw `mod/ugc_<id>.mod`), confirm the patch checkbox is unchecked, click **Undo / Toggle Last** to restore both, and confirm **Apply to Paradox** reports unapplied changes. (If no live browser/Steam unsubscribe setup is available in the run environment, note it explicitly in the report/PR description so final acceptance verifies it.)
