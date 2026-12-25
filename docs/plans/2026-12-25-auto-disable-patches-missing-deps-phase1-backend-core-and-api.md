# Auto-Disable Patches When Tracked Source Mods Are Missing — Phase 1 Implementation Plan

**Spec:** `docs/specs/2026-12-25-auto-disable-patches-missing-deps-design.md`  
**Phase:** 1 of 2 (`backend-core-and-api`)  
**Scope:** Backend only (`stellaris_codex/`, `tests/test_auto_disable_patches.py`). No frontend or static bundle changes in Phase 1.

---

## Files to Modify / Create

1. `stellaris_codex/patch/staleness.py` — add `auto_disable_patches_with_missing_sources` helper and `AutoDisabledPatch` dataclass.
2. `stellaris_codex/api/schemas.py` — add `AutoDisabledPatchDto`, `explicitly_enabled_patch_ids` on `UpdatePlaysetRequest`, and `auto_disabled_patches` + `auto_disable_seq` on `StatusResponse` and `SyncWorkshopResponse`.
3. `stellaris_codex/api/state.py` — add latched `last_auto_disabled_patches` / `auto_disable_seq`, hook inside `_reindex_unlocked` (between `_refresh_descriptors()` and `resolve_active()`, skipped when `self.read_only`), and expose fields in `status_payload()`.
4. `stellaris_codex/api/routers/playsets.py` — run helper inside `update_playset` (`PUT /api/playsets/{slug}`) when `req.items is not None` and `valid == state.active_slug`, always returning `"auto_disabled_patches": [...]`, and include `auto_disabled_patches` + `auto_disable_seq` on `sync_workshop` response.
5. `tests/test_auto_disable_patches.py` (new) — comprehensive unit and API tests.

---

## Step 1: Add Helper to `stellaris_codex/patch/staleness.py`

1. Define regex and dataclass:
   ```python
   _CODEX_PATCH_ID_RE = re.compile(r"^mod/codex_patch_([^/]+)\.mod$", re.IGNORECASE)
   _UGC_ID_RE = re.compile(r"^mod/ugc_(\d+)\.mod$", re.IGNORECASE)

   @dataclass(frozen=True)
   class AutoDisabledPatch:
       slug: str
       name: str
       registry_id: str
       missing_source_ids: tuple[str, ...]
       missing_source_names: tuple[str, ...]
       active_source_ids: tuple[str, ...]
       active_source_names: tuple[str, ...]

       def to_dict(self) -> dict[str, Any]:
           return {
               "slug": self.slug,
               "name": self.name,
               "registry_id": self.registry_id,
               "missing_source_ids": list(self.missing_source_ids),
               "missing_source_names": list(self.missing_source_names),
               "active_source_ids": list(self.active_source_ids),
               "active_source_names": list(self.active_source_names),
           }
   ```

2. Add helper:
   ```python
   def _resolve_source_mod_name(
       registry_id: str,
       descriptor_map: Mapping[str, ModDescriptor],
       steam_items_cache: Mapping[str, Mapping[str, Any]] | None,
   ) -> str:
       desc = descriptor_map.get(registry_id)
       if desc is not None and desc.name:
           return desc.name
       if steam_items_cache:
           m = _UGC_ID_RE.match(registry_id)
           if m:
               item = steam_items_cache.get(m.group(1))
               if isinstance(item, Mapping):
                   title = str(item.get("title") or "").strip()
                   if title:
                       return title
       return registry_id
   ```

3. Add `auto_disable_patches_with_missing_sources`:
   ```python
   def auto_disable_patches_with_missing_sources(
       items: list[PlaysetItem],
       descriptor_map: Mapping[str, ModDescriptor],
       patch_workspace: PatchWorkspace | None,
       *,
       user_dir: Path | None,
       explicitly_enabled_patch_ids: Collection[str] = (),
       steam_items_cache: Mapping[str, Mapping[str, Any]] | None = None,
   ) -> list[AutoDisabledPatch]:
   ```
   Behavior:
   - Return `[]` immediately if `patch_workspace is None`, `user_dir is None`, or `not descriptor_map`.
   - Build `active_enabled_registry_ids`:
     ```python
     active_enabled_registry_ids = {
         item.registry_id
         for item in items
         if item.type == "mod" and item.enabled and item.registry_id in descriptor_map
     }
     ```
   - Build `skip_ids = set(explicitly_enabled_patch_ids)`.
   - Skip any item whose `registry_id` is not a non-empty `str`.
   - Iterate `items`; for each enabled `mod` item whose `registry_id` is a `str` matching `_CODEX_PATCH_ID_RE`:
     - If `item.registry_id in skip_ids`: continue.
     - Extract `slug = match.group(1)`.
     - Wrap `patch_workspace.load_entries(slug)` in `except (GitUnavailableError, OSError, ValueError) as exc: logger.warning(...); continue`. (Invalid slug, missing patch dir, or git error fails open — never raises.)
     - Collect `tracked_sources = {e.source_registry_id for e in entries if e.source_registry_id and e.source_registry_id != "vanilla"}`. (Includes entries with empty `source_hash`; skips vanilla, empty `source_registry_id`, and unreadable/corrupt entry files that `load_entries` already drops.)
     - If `not tracked_sources`: continue.
     - Compute `missing = sorted(tracked_sources - active_enabled_registry_ids)` and `still_active = sorted(tracked_sources & active_enabled_registry_ids)`.
     - If `missing`:
       - Set `item.enabled = False`.
       - Resolve `patch_name` lazily (no Git/`list_patches()` calls): `descriptor_map[item.registry_id].name` if present, else read `name` from `<patch_workspace.root>/<slug>/patch.json` (guarded by `except (OSError, ValueError, TypeError)`), else `slug`.
       - Append `AutoDisabledPatch(...)` with names resolved via `_resolve_source_mod_name`.
   - Return the list of `AutoDisabledPatch`.

---

## Step 2: Update `stellaris_codex/api/schemas.py`

1. Add DTO:
   ```python
   class AutoDisabledPatchDto(BaseModel):
       slug: str
       name: str
       registry_id: str
       missing_source_ids: list[str] = Field(default_factory=list)
       missing_source_names: list[str] = Field(default_factory=list)
       active_source_ids: list[str] = Field(default_factory=list)
       active_source_names: list[str] = Field(default_factory=list)
   ```
2. On `UpdatePlaysetRequest` (check its definition in `stellaris_codex/api/schemas.py` or `stellaris_codex/api/routers/playsets.py`): add:
   ```python
   explicitly_enabled_patch_ids: list[str] = Field(default_factory=list)
   ```
3. On `SyncWorkshopResponse`: add:
   ```python
   auto_disabled_patches: list[AutoDisabledPatchDto] = Field(default_factory=list)
   auto_disable_seq: int = 0
   ```
4. On `StatusResponse`: add:
   ```python
   auto_disabled_patches: list[AutoDisabledPatchDto] = Field(default_factory=list)
   auto_disable_seq: int = 0
   ```

---

## Step 3: Hook in `stellaris_codex/api/state.py`

1. Import `_utc_now_iso` from `stellaris_codex.api.deps`.
2. Initialize in `CodexState.__init__` as a single atomically replaced tuple:
   ```python
   self._auto_disable_event: tuple[int, list[dict[str, Any]]] = (0, [])
   ```
3. Add helper method `_maybe_auto_disable_missing_dep_patches(self) -> list[dict[str, Any]]`:
   - Return `[]` if `self.read_only`, `self.active_slug is None`, `self.paths.user_dir is None`, or `not self.descriptor_map`.
   - Wrap the entire body in `try: ... except Exception as exc: logger.warning("Auto-disable missing patch deps check failed: %s", exc); return []` so a corrupt playset file or transient save error never marks indexing as `error` or causes a 503.
   - Load active playset via `self.store.get_playset(self.active_slug)`.
   - Load Steam items cache via `self.steam_client._load_cache().get("items")` inside `except Exception: steam_items = None`.
   - Call `auto_disable_patches_with_missing_sources(ps.items, self.descriptor_map, self.workspace, user_dir=self.paths.user_dir, steam_items_cache=steam_items)`.
   - If non-empty:
     - Update `ps.updated_at = _utc_now_iso()`.
     - Save via `self.store.save_playset(ps)` (reusing the default `auto_edit` snapshot).
     - Convert to `dicts = [d.to_dict() for d in disabled]`.
     - Replace tuple atomically: `self._auto_disable_event = (self._auto_disable_event[0] + 1, dicts)`.
     - Return `dicts`.
   - Return `[]`.
4. Call `self._maybe_auto_disable_missing_dep_patches()` inside `_reindex_unlocked` right after `self._refresh_descriptors()` (line `485`) and before `self.resolve_active(...)` (line `525`).
   - Because `_reindex_unlocked` handles sync `/api/reindex`, background `/api/reindex`, Sync Workshop's internal reindex, startup indexing, and post-deploy reindex, this single call covers all of them with zero duplicate `resolve_active()` calls.
5. Expose in `status_payload()` by reading the single tuple into a local inside the existing locked block (or atomic local read `auto_disable_seq, auto_disabled_patches = self._auto_disable_event`):
   ```python
   "auto_disabled_patches": list(auto_disabled_patches),
   "auto_disable_seq": auto_disable_seq,
   ```

---

## Step 4: Wire `PUT /api/playsets/{slug}` & `SyncWorkshopResponse` in `stellaris_codex/api/routers/playsets.py`

1. In `update_playset` (`PUT /api/playsets/{slug}`):
   - After `calculate_link_enforcement(...)` and before `state.store.save_playset(ps)`, initialize `auto_disabled_patches: list[dict[str, Any]] = []`.
   - Only when `req.items is not None` and `valid == state.active_slug`:
     - Wrap in `try: ... except Exception as exc: logger.warning("Auto-disable missing patch deps check failed on save: %s", exc)`:
       - Load `steam_items = state.steam_client._load_cache().get("items")` safely (fail-open).
       - Run `disabled = auto_disable_patches_with_missing_sources(ps.items, state.descriptor_map, state.workspace, user_dir=state.paths.user_dir, explicitly_enabled_patch_ids=req.explicitly_enabled_patch_ids, steam_items_cache=steam_items)`.
       - Set `auto_disabled_patches = [d.to_dict() for d in disabled]`.
   - Return `"auto_disabled_patches": auto_disabled_patches` in the JSON response (always a list, `[]` when none).
   - Note: `state.store.save_playset(ps)` automatically writes the `auto_edit` snapshot.
2. In `sync_workshop`:
   - Capture `pre_seq = state._auto_disable_event[0]` inside `with state._lock:` before calling `_reindex_unlocked`.
   - After the optional re-index (still inside `with state._lock:` or atomic tuple read), read `post_seq, post_patches = state._auto_disable_event`.
   - Return `"auto_disabled_patches": list(post_patches) if post_seq > pre_seq else []` and `"auto_disable_seq": post_seq if post_seq > pre_seq else pre_seq` so a no-op sync never echoes an earlier event.

---

## Step 5: Write Backend Tests in `tests/test_auto_disable_patches.py`

Cover every case from Spec §5:
1. Disabling a mod via `PUT /api/playsets/{slug}` auto-disables an enabled patch tracking that mod, returns `auto_disabled_patches` with missing mod name, and saves an `auto_edit` snapshot whose items still have **both** the mod and the patch enabled.
2. Combo patch (entries for Mod A + Mod B): disabling Mod A auto-disables the patch and populates `active_source_names` with Mod B.
3. Vanilla-only and empty-`source_registry_id` entries are never auto-disabled.
4. Entry with non-empty `source_registry_id` and empty `source_hash` **is** tracked and triggers auto-disable when missing.
5. Unreadable/corrupt entry file, patch-shaped invalid slug, and non-string/null `registry_id` fail open (save/reindex succeeds, patch stays enabled).
6. Enabled mod whose descriptor is absent from `descriptor_map` triggers auto-disable on Re-index / Sync Workshop and resolves the missing mod name from the Steam metadata cache (`steam_meta.json`).
7. Empty `descriptor_map` or `user_dir=None` disables nothing.
8. `explicitly_enabled_patch_ids` allows manual re-enable while a source mod is still missing; a stale full-list echo without `explicitly_enabled_patch_ids` still auto-disables.
9. Inactive playset PUT (`valid != state.active_slug`) skips auto-disable.
10. `CodexState.reindex()` with `read_only=True` skips auto-disable (assert playset bytes unchanged, no `.snapshots` dir created, `auto_disable_seq == 0`).
11. Re-index increments `auto_disable_seq`, populates `status_payload()["auto_disabled_patches"]`, and does not touch other playsets or `user_dir/mod/`; a second no-op re-index leaves `auto_disable_seq` unchanged and creates no new snapshot.
12. Post-deploy re-index: deploying a patch whose source mod is missing returns `deployed: True`, disables the patch in the active playset, advances `auto_disable_seq`, leaves files in `user_dir/mod/`, and keeps an `auto_edit` snapshot matching the pre-deploy state.
13. `sync-workshop` response includes `auto_disabled_patches` and `auto_disable_seq` only when this sync advanced the seq (otherwise `[]` and the pre-call seq).

---

## Step 6: Verification

Run:
- `ruff check stellaris_codex tests`
- `pytest`
Commit cleanly on `feat/auto-disable-patches-missing-deps` (never run `git push` or `gh pr`).
