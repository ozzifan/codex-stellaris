# Stellaris Codex (Sub-project 2: Multi-Patch Mod Builder & Deployer) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Build a Git-backed **Multi-Patch Mod Builder & Deployer** (`stellaris_codex/patch/` + FastAPI routes + React UI) that lets users resolve Tier 1 and Tier 2 Stellaris conflicts (1-click winner, side-by-side manual merge, or custom entries) into multiple independent local patch mods with automatic ASCII/UTF-8 filename ordering, `@var` preservation, binary Tier-1 support, Git history/revert/restore, and safe `.codex_managed` deployment.

**Architecture:** `PatchWorkspace` manages `<data_root>/codex_patches/` as a single Git repo (with `.deploy_state.json` gitignored inside `codex_patches/.gitignore`), storing `patch.json`, `entries/<entry_id>.json`, `blobs/<entry_id>.bin`, and `mod_tree/` per patch. `materializer.py` deterministically builds `mod_tree/` from `entries/` + `blobs/` (handling `@var` emission/splitting, `defines` `NGroup`, per-namespace `events`, and UTF-8 BOM `localisation/replace/`), while `deploy.py` safely stages and swaps `user_dir/mod/codex_patch_<slug>/` + `.mod`, updates the active playset, and triggers incremental re-indexing.

**Tech Stack:** Python 3.11+, `fastapi>=0.115`, `uvicorn>=0.30`, `httpx>=0.27`, `pytest>=8.0`, `git` CLI; Node 20+, Vite, React, TypeScript, Tailwind CSS.

**Spec:** `docs/superpowers/specs/2026-12-14-stellaris-codex-patch-builder-design.md`

## Global Constraints

- `/codex_patches/` is anchored with leading `/` in `.gitignore`; `stellaris_codex/static/` is committed.
- All `PatchWorkspace` mutations and `CodexState` re-index calls are serialized with a `threading.Lock`.
- `shutil.which("git")` is checked on workspace operations (`HTTP 503` if missing).
- Strict validation: patch slugs `^[a-z0-9][a-z0-9_-]*$`, entry IDs `^[a-z0-9][a-z0-9_-]*$`, Git SHAs `^[0-9a-f]{7,40}$`.
- `.deploy_state.json` is gitignored inside `codex_patches/.gitignore` so Git working tree stays clean for `git revert` and `restore`.
- `deploy` and `undeploy` enforce `get_paradox_process_status()` (`HTTP 409 Conflict` if Stellaris/Launcher running) and `.codex_managed` ownership guard, using a Windows-safe 3-step directory swap.

## Review Focus

1. **File-scoped `@var` transitive extraction & conflicting-`@var` file split:** Resolving a block referencing `@base_cost` (defined via `@cost_unit`) outside `common/scripted_variables/` must capture both in `local_vars` and emit them at the top of `mod_tree/...`; two entries sharing a target file with conflicting `@base_cost` values must split the second entry into `<stem>_<entry_id><ext>`. *(Pinned in Task 2: `test_local_vars_extraction_and_conflicting_var_split`)*
2. **Binary Tier-1 `.dds` verbatim byte copy:** Resolving a `.dds` Tier-1 file conflict must store raw bytes in `blobs/<entry_id>.bin` and copy identical bytes into `mod_tree/`, never decoding/re-encoding as UTF-8. *(Pinned in Task 2: `test_binary_entry_verbatim_copy` and Task 5: `test_binary_tier1_resolve_and_deploy`)*
3. **Clean Git tree with `.deploy_state.json`, per-patch `latest_sha`, and scoped `<slug>/` `restore`:** Recording `last_deployed_sha` for Patch A must NOT dirty Git or mark Patch B as unpublished; `git revert` must succeed cleanly; scoped `restore` on Patch A must NOT delete Patch B created later. *(Pinned in Task 3: `test_deploy_state_isolation_revert_and_scoped_restore`)*
4. **Windows-safe 3-step redeploy & `.codex_managed` ownership guard:** Redeploying over an existing non-empty `.codex_managed` directory must succeed cleanly, preserve existing playset position, and refuse to touch any unmanaged folder lacking `.codex_managed`. *(Pinned in Task 4: `test_redeploy_3step_swap_preserves_position_and_unmanaged_guard`)*
5. **`MERGE`/`DUPL`/`REPLACE_PATH` `HTTP 400` guard & non-ASCII `LIOS` `HTTP 409`:** Resolving an object conflict in `common/on_actions` (`MERGE`) or `common/name_lists` (`DUPL`) must return `HTTP 400`; resolving a `LIOS` conflict where a mod uses a non-ASCII leading filename (`伞...txt`) must return `HTTP 409` with `{ reason, blocking_relpath }`. *(Pinned in Task 2: `test_rule_eligibility_and_non_ascii_lios` and Task 5: `test_merge_400_and_non_ascii_lios_409`)*

---

## File Structure

- Backend:
  - `stellaris_codex/index/rules.py` (modify: add 41 missing 4.5.4 wiki folders, fix 10 wiki mismatches)
  - `stellaris_codex/index/resolver.py` (modify: add `read_layer_bytes`)
  - `stellaris_codex/playsets/paradox_sync.py` (modify: preserve existing `createdOn`, return `skipped_unregistered_mods`)
  - `stellaris_codex/patch/__init__.py`
  - `stellaris_codex/patch/materializer.py` (filename selection, `@var` extraction/split, `defines`/`events`/`yml`/binary materialization)
  - `stellaris_codex/patch/workspace.py` (`PatchWorkspace`, Git repo init/commit/history/diff/revert/restore, `.deploy_state.json`)
  - `stellaris_codex/patch/deploy.py` (`.codex_managed` guard, 3-step swap, `.mod` writer, playset integration, undeploy)
  - `stellaris_codex/api/app.py` (modify: `threading.Lock`, 14 `/api/patches*` routes, `patched_by` + `hide_patched` on `/api/conflicts`)
- Frontend:
  - `web/src/api/types.ts`, `web/src/api/client.ts` (modify: patch types & API wrappers)
  - `web/src/components/ManualMergeModal.tsx` (new: side-by-side manual merge modal)
  - `web/src/views/PatchBuilderView.tsx` (new: left sidebar + Entries/Editor + Git History sub-tabs)
  - `web/src/components/ConflictDiffDrawer.tsx`, `web/src/views/ConflictsView.tsx`, `web/src/App.tsx` (modify)
  - `stellaris_codex/static/` (rebuilt production bundle)
- Docs & Tests:
  - `README.md` (modify: add Sub-project 2 Patch Builder documentation)
  - `tests/test_resolver.py`, `tests/test_playsets_sync.py`, `tests/test_api.py` (extend)
  - `tests/test_patch_materializer.py`, `tests/test_patch_workspace.py`, `tests/test_patch_deploy.py` (new)

---

### Task 1: Sub-project 1 Alignment (`rules.py` & `paradox_sync.py`)

**Files:**
- Modify: `stellaris_codex/index/rules.py`
- Modify: `stellaris_codex/playsets/paradox_sync.py`
- Test: `tests/test_resolver.py`, `tests/test_playsets_sync.py`

**Interfaces:**
- Produces:
  - `rules.py`: Updated `_BASE_RULES` matching Stellaris 4.5.4 Wiki (adding `agreement_term_values`, `scripted_actions`, `council_agendas`, `agreement_presets`, `diplomacy_economy`, `portrait_categories`, `portrait_sets`, `frontend_backgrounds`, etc. and fixing `ambient_objects`, `colors`, `graphical_culture`, `inline_scripts`, `observation_station_missions`, `opinion_modifiers`, `planet_classes`, `random_names`, `section_templates`, `species_names`).
  - `paradox_sync.py`: `apply_playset_to_paradox(...)` preserves `createdOn` on existing SQLite playset rows and includes `"skipped_unregistered_mods": list[str]` in its returned summary dict.

- [ ] **Step 1: Add failing tests in `tests/test_resolver.py` and `tests/test_playsets_sync.py`**

```python
# In tests/test_resolver.py
def test_wiki_454_rules_alignment():
    assert lookup_folder_rule("common/agreement_term_values/00_a.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/scripted_actions/00_a.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/council_agendas/00_a.txt", "4.5")[1].rule == "LIOS"
    assert lookup_folder_rule("common/inline_scripts/00_a.txt", "4.5")[1].rule == "DUPL"
    assert lookup_folder_rule("common/colors/00_c.txt", "4.5")[1].rule == "FILE_ONLY"
    assert lookup_folder_rule("common/opinion_modifiers/00_o.txt", "4.5")[1].rule == "LIOS"  # DUPL/LIOS -> LIOS-capable

# In tests/test_playsets_sync.py
def test_apply_preserves_existing_created_on_and_reports_unregistered_mods(...):
    # Re-applying to an existing playset 'Old' must keep createdOn == 1700000000000
    # and an unregistered local mod 'mod/codex_patch_x.mod' must appear in result['skipped_unregistered_mods']
```

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_resolver.py tests/test_playsets_sync.py -v`
Expected: FAIL on missing/mismatched rules and overwritten `createdOn` / missing `skipped_unregistered_mods`.

- [ ] **Step 3: Update `rules.py` and `paradox_sync.py`**

Update `_BASE_RULES` in `rules.py` and update `apply_playset_to_paradox` in `paradox_sync.py` so updating an existing playset row updates `isActive` / `loadOrder` without overwriting `createdOn`, and collects `skipped_unregistered_mods` when a `registry_id` is absent from SQLite `mods`.

- [ ] **Step 4: Run tests & commit**

Run: `pytest tests/test_resolver.py tests/test_playsets_sync.py -v`
Expected: PASS

```bash
git add stellaris_codex/index/rules.py stellaris_codex/playsets/paradox_sync.py tests/test_resolver.py tests/test_playsets_sync.py
git commit -m "fix: align Stellaris 4.5.4 wiki rules and preserve createdOn in paradox_sync"
```

---

### Task 2: Deterministic Stellaris File Materializer (`materializer.py`)

**Files:**
- Create: `stellaris_codex/patch/__init__.py`, `stellaris_codex/patch/materializer.py`
- Test: `tests/test_patch_materializer.py`

**Interfaces:**
- Consumes: `Path`
- Produces (`stellaris_codex.patch.materializer`):
  - `PatchEntry` dataclass (`entry_id`, `tier`, `category`, `key`, `rule`, `conflict_id`, `source_mod`, `source_relpath`, `target_filename`, `content_kind`, `local_vars`, `content`, `blob_path`, `updated_at`)
  - `FilenameSelectionError(Exception)` (holds `status_code: int`, `reason: str`, `blocking_relpath: str | None = None`)
  - `choose_target_filename(rule: str, category: str, slug: str, existing_basenames: list[str], source_relpath: str = "") -> str`
  - `extract_referenced_local_vars(file_text: str, block_text: str) -> dict[str, str]`
  - `materialize_patch_tree(patch_dir: Path, slug: str, entries: list[PatchEntry]) -> list[str]`

- [ ] **Step 1: Write failing tests in `tests/test_patch_materializer.py`**

Include concrete tests for:
1. `test_rule_eligibility_and_non_ascii_lios`: `MERGE`/`DUPL`/`REPLACE_PATH` raise `FilenameSelectionError(400)`; `LIOS` escalates `~` past `~~~a.txt` and preserves `.gui` extension; non-ASCII `伞ow.txt` raises `FilenameSelectionError(409, blocking_relpath="伞ow.txt")`; `FIOS` escalates `!` past `!00_a.txt`.
2. `test_local_vars_extraction_and_conflicting_var_split`: transitive `@base -> @unit` extraction from source text; conflicting `@base` values across two entries in the same `target_filename` split the second entry into `<stem>_<entry_id><ext>`.
3. `test_defines_events_loca_and_stale_cleanup`: `NGroup = { ... }` wrapping, per-namespace `events/` headers, UTF-8 BOM + `l_english:` for `localisation/replace/`, and stale file removal when an entry is deleted.
4. `test_binary_entry_verbatim_copy`: `.dds` bytes in `blobs/<entry_id>.bin` copied byte-for-byte into `mod_tree/`.

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_patch_materializer.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `stellaris_codex/patch/__init__.py` and `stellaris_codex/patch/materializer.py`**

Implement `PatchEntry`, `FilenameSelectionError`, `choose_target_filename` (UTF-8 byte comparisons, extension preservation via `Path(source_relpath).suffix`), `extract_referenced_local_vars` (transitive fixed-point scan of `@[A-Za-z0-9_]+` tokens against top-level `@var = ...` definitions), and `materialize_patch_tree` (clean `mod_tree/` rebuild, `@var` conflict splitting, `defines` grouping, per-namespace `events` grouping, `localisation/replace/` BOM + `l_english:`, and binary blob copying).

- [ ] **Step 4: Run tests & commit**

Run: `pytest tests/test_patch_materializer.py -v`
Expected: PASS

```bash
git add stellaris_codex/patch/__init__.py stellaris_codex/patch/materializer.py tests/test_patch_materializer.py
git commit -m "feat(patch): add deterministic Stellaris file materializer with @var and binary support"
```

---

### Task 3: Git-Backed Patch Workspace (`workspace.py`)

**Files:**
- Create: `stellaris_codex/patch/workspace.py`
- Test: `tests/test_patch_workspace.py`

**Interfaces:**
- Consumes: `validate_slug`, `PatchEntry`, `materialize_patch_tree`
- Produces (`stellaris_codex.patch.workspace`):
  - `GitUnavailableError(RuntimeError)`, `GitConflictError(RuntimeError)`, `PatchMeta`
  - `PatchWorkspace(root: Path)` (`list_patches`, `get_patch`, `create_patch`, `update_patch_meta`, `delete_patch`, `upsert_entry`, `delete_entry`, `get_deploy_state`, `set_deploy_state`, `get_history`, `get_commit_diff`, `revert_or_restore`, `resolve_patched_conflicts`)

- [ ] **Step 1: Write failing tests in `tests/test_patch_workspace.py`**

Include concrete tests for:
- `test_workspace_auto_init_crud_and_validation`: `git init -b main` + repo-local config, `.gitignore` containing `.deploy_state.json`, slug/entry/SHA validation rejecting traversal/invalid strings.
- `test_deploy_state_isolation_revert_and_scoped_restore`: setting `.deploy_state.json` for `patch-a` keeps `git status` clean and leaves `patch-b` `needs_deploy` untouched; `git revert` on a commit succeeds (`rc 0`); `mode="restore"` with `slug="patch-a"` restores `patch-a` while keeping `patch-b` created after `<sha>`; whole-repo `restore` removes later files while preserving `.deploy_state.json`.

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_patch_workspace.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `stellaris_codex/patch/workspace.py`**

Implement `PatchWorkspace` with `shutil.which("git")` guard (`GitUnavailableError`), per-patch `git log -n 1 --format=%H -- <slug>/` for `latest_sha`, `.deploy_state.json` untracked sidecar, `git revert --no-edit` + `--abort` on conflict (`GitConflictError`), scoped `<slug>/` vs whole-repo `git read-tree --reset -u` restore, and `resolve_patched_conflicts()` mapping `conflict_id -> [{ slug, name, entry_id, deployed }]`.

- [ ] **Step 4: Run tests & commit**

Run: `pytest tests/test_patch_workspace.py -v`
Expected: PASS

```bash
git add stellaris_codex/patch/workspace.py tests/test_patch_workspace.py
git commit -m "feat(patch): add Git-backed PatchWorkspace with scoped restore and deploy sidecar"
```

---

### Task 4: Safe Patch Deployer & Playset Integration (`deploy.py`)

**Files:**
- Create: `stellaris_codex/patch/deploy.py`
- Test: `tests/test_patch_deploy.py`

**Interfaces:**
- Consumes: `PatchWorkspace`, `PlaysetStore`, `ParadoxRunningError`, `get_paradox_process_status`, `materialize_patch_tree`
- Produces (`stellaris_codex.patch.deploy`):
  - `UnmanagedModError(RuntimeError)`
  - `deploy_patch(workspace: PatchWorkspace, slug: str, user_dir: Path, playset_store: PlaysetStore, active_slug: str | None) -> dict`
  - `undeploy_patch(workspace: PatchWorkspace, slug: str, user_dir: Path, playset_store: PlaysetStore, active_slug: str | None) -> dict`

- [ ] **Step 1: Write failing tests in `tests/test_patch_deploy.py`**

Include concrete tests for:
1. `test_redeploy_3step_swap_preserves_position_and_unmanaged_guard`:
   - First deploy writes `user_dir/mod/codex_patch_<slug>/` (with `.codex_managed` & `descriptor.mod`), `user_dir/mod/codex_patch_<slug>.mod` (POSIX `path=...`), sets `.deploy_state.json`, appends `mod/codex_patch_<slug>.mod` to active playset.
   - Moving the patch mod to index 0 in the active playset, editing the patch, and redeploying performs the Windows-safe 3-step swap cleanly, cleans up `.codex_staging_*` / `.codex_old_*`, and **preserves index 0** in the playset.
   - If `user_dir/mod/codex_patch_<slug>/` exists WITHOUT `.codex_managed`, `deploy_patch` and `undeploy_patch` raise `UnmanagedModError`.
2. `test_deploy_process_guard_and_undeploy_other_playsets`:
   - `ParadoxRunningError` raised when `get_paradox_process_status()["blocked_apply"]` is `True`.
   - `undeploy_patch` removes `mod/codex_patch_<slug>.mod` from active playset, clears `.deploy_state.json`, deletes `.codex_managed` dir + `.mod`, and returns `other_playsets_referencing: ["second-pack"]` when another playset lists it.
3. `test_deployed_patch_wins_conflict_in_world_index`:
   - Full `resolve_world_index` check proving a deployed `LIOS` patch mod (`~zz_codex_<slug>.txt`) actually wins over Mod A and Mod B in `WorldIndex`.

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_patch_deploy.py -v`
Expected: FAIL with `ModuleNotFoundError`

- [ ] **Step 3: Implement `stellaris_codex/patch/deploy.py`**

Implement `deploy_patch` and `undeploy_patch` with `get_paradox_process_status()` check, `.codex_managed` verification, leftover `.codex_staging_<slug>` cleanup, 3-step directory swap with rollback, atomic `.mod` descriptor write, `.deploy_state.json` update, and active playset append/preserve-position logic.

- [ ] **Step 4: Run tests & commit**

Run: `pytest tests/test_patch_deploy.py -v`
Expected: PASS

```bash
git add stellaris_codex/patch/deploy.py tests/test_patch_deploy.py
git commit -m "feat(patch): add safe patch deployer with .codex_managed guard and 3-step swap"
```

---

### Task 5: FastAPI `/api/patches/*` Endpoints, `read_layer_bytes`, `patched_by` & `hide_patched`

**Files:**
- Modify: `stellaris_codex/index/resolver.py` (add `read_layer_bytes`)
- Modify: `stellaris_codex/api/app.py` (add `threading.Lock`, `PatchWorkspace`, 14 `/api/patches*` routes, `patched_by` + `hide_patched` on `/api/conflicts`, `conflict_id` resolution with `local_vars` + binary bytes + `400`/`409` guards)
- Modify: `tests/test_api.py`

**Interfaces:**
- Consumes: `PatchWorkspace`, `deploy_patch`, `undeploy_patch`, `choose_target_filename`, `extract_referenced_local_vars`, `FilenameSelectionError`, `GitUnavailableError`, `GitConflictError`, `UnmanagedModError`
- Produces:
  - `resolver.py`: `read_layer_bytes(layer: VfsLayerInput, relpath: str) -> bytes`
  - `app.py`: All 14 `/api/patches*` endpoints (with `/api/patches/history*` registered before `/api/patches/{slug}`), `hide_patched` & `patched_by` on `GET /api/conflicts`, `POST /api/patches/{slug}/resolve-conflict`, and `skipped_unregistered_mods` surfaced in `POST /api/playsets/{slug}/apply`.

- [ ] **Step 1: Add failing API tests in `tests/test_api.py`**

Include concrete tests for:
1. `test_patch_lifecycle_resolve_deploy_and_winning_layer`: create patch -> `POST /api/patches/{slug}/resolve-conflict` -> `GET /api/conflicts` shows `patched_by` & `hide_patched=true` filters it -> `POST /api/patches/{slug}/deploy` -> `WorldIndex` now shows `mod/codex_patch_<slug>.mod` as `winner_layer` -> `GET /api/patches/history` & `diff` & `revert`/`restore` -> `POST /api/patches/{slug}/undeploy`.
2. `test_binary_tier1_resolve_and_deploy`: `.dds` Tier-1 conflict resolved via `resolve-conflict` stores exact binary bytes (`content_kind == "binary"`) and deploys identical bytes.
3. `test_merge_400_and_non_ascii_lios_409`: `common/on_actions` object resolve returns `400`; `伞ow.txt` `LIOS` object resolve returns `409` with `blocking_relpath`.
4. `test_history_route_not_shadowed_by_slug`: `GET /api/patches/history` returns `200` list (not treated as `slug="history"`).

- [ ] **Step 2: Run tests to verify failure**

Run: `pytest tests/test_api.py -v`
Expected: FAIL on missing `/api/patches*` endpoints and `patched_by`.

- [ ] **Step 3: Implement `read_layer_bytes` in `resolver.py` and `/api/patches*` + `Lock` in `app.py`**

Wire `self._lock = threading.Lock()` around `PatchWorkspace` mutations, `deploy`, `undeploy`, and `reindex`. Ensure `GET /api/patches/history`, `GET /api/patches/history/{sha}/diff`, and `POST /api/patches/history/{sha}/revert` are registered before `/api/patches/{slug}`.

- [ ] **Step 4: Run tests & commit**

Run: `pytest -v`
Expected: PASS (all existing + new Sub-project 2 tests pass)

```bash
git add stellaris_codex/index/resolver.py stellaris_codex/api/app.py tests/test_api.py
git commit -m "feat(api): add /api/patches endpoints, conflict patching, and binary support"
```

---

### Task 6: Web UI (`PatchBuilderView`, `ManualMergeModal`, `ConflictsView`/`ConflictDiffDrawer` Resolve Bar), Static Build & `README.md`

**Files:**
- Modify: `web/src/api/types.ts`, `web/src/api/client.ts`
- Create: `web/src/components/ManualMergeModal.tsx`, `web/src/views/PatchBuilderView.tsx`
- Modify: `web/src/components/ConflictDiffDrawer.tsx`, `web/src/views/ConflictsView.tsx`, `web/src/App.tsx`
- Generate: `stellaris_codex/static/`
- Modify: `README.md`

**Interfaces:**
- Consumes: All `/api/patches*` and updated `/api/conflicts*` endpoints from Task 5.
- Produces: Complete Patch Builder UI, Conflict-to-Patch resolve controls, compiled `stellaris_codex/static/` bundle, and updated `README.md`.

- [ ] **Step 1: Update `web/src/api/types.ts` and `web/src/api/client.ts`**

Add TypeScript types (`PatchSummary`, `PatchDetail`, `PatchEntryDto`, `PatchCommitDto`, `PatchedByBadge`, `ResolveConflictRequest`, etc.) and typed API client functions for all 14 `/api/patches*` endpoints + `hide_patched`.

- [ ] **Step 2: Create `ManualMergeModal.tsx` and `PatchBuilderView.tsx`**

- `ManualMergeModal`: Side-by-side modal with editable patch textarea (seeded from left or right layer) alongside the opposing layer's read-only reference + optional `target_filename` override.
- `PatchBuilderView`: Left sidebar of patch mods (`Deployed` / `Unpublished Changes` pills, `+ New Patch`, `Deploy`, `Undeploy`, `Delete`, disabled Deploy/Undeploy when `paradoxStatus.blocked_apply` is true) + Main Pane with **Entries & Editor** sub-tab (searchable entries, `+ Add Custom Entry`, monospace editor + `Save & Commit` + `Delete Entry`) and **Git History** sub-tab (filterable commits, colorized unified diff viewer, `Revert Commit`, `Restore Tree Here` with confirmation on whole-repo restore).

- [ ] **Step 3: Update `ConflictsView.tsx`, `ConflictDiffDrawer.tsx`, and `App.tsx`**

- `ConflictsView`: Add **Hide Patched** toggle and `Patched (<name>)` badges on rows.
- `ConflictDiffDrawer`: Add Target Patch selector (existing patch or `+ New Patch…`), 1-click **Take Left** / **Take Right** buttons, **Manual Merge / Edit** button opening `ManualMergeModal`, disabled object-patch tooltip on `MERGE`/`DUPL`/`REPLACE_PATH`, binary asset notice (1-click raw byte copy, text merge disabled), and non-ASCII `409` fallback notice.
- `App.tsx`: Add **Patch Builder** top-level tab with badge, refresh patches/conflicts after resolve/deploy/undeploy, and show `skipped_unregistered_mods` reminder when `Apply to Paradox` returns unregistered local patches.

- [ ] **Step 4: Update `README.md` & run full verification**

- Document Sub-project 2 (Multi-Patch Mod Builder, 1-click conflict resolution, `@var` & binary support, Git history/revert, `.codex_managed` deploy + Paradox Launcher scan note) in `README.md`.
- Run:
  1. `cd web && npx tsc --noEmit && npm run build` (delete `web/tsconfig.tsbuildinfo` if generated)
  2. `pytest -v`
  3. `python run.py --check` (verify exit 0)
  4. `git status --short` (confirm clean)

- [ ] **Step 5: Commit**

```bash
git add web/ stellaris_codex/static/ README.md
git commit -m "feat(web): add PatchBuilderView, ManualMergeModal, conflict resolve bar, and docs"
```
