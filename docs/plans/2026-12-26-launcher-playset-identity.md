# Launcher Playset Identity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Apply to Paradox writes to the launcher playset it wrote before, found by a stored ID, and asks before taking over one that only shares the name.

**Architecture:** `Playset` gains `launcher_playset_id`. A read-only function in `paradox_sync.py` decides between "linked", "matches by name" and "create"; `apply_playset_to_paradox` writes to the ID it is given and no longer looks anything up by name. The Apply route returns the matches as a question, the web app shows a dialog and sends the answer.

**Tech Stack:** Python 3.11+, FastAPI, sqlite3, React/TypeScript, vitest.

**Spec:** `docs/specs/2026-12-26-launcher-playset-identity-design.md`

## Global Constraints

- Python 3.11 syntax; paths work on Windows and Linux.
- Backups, running-process checks and the written mod list do not change.
- Asking changes nothing on disk and happens before links are enforced and backups are made.
- Live means: the row exists, `isRemoved` is not set and `state` is not `'removedByUser'`. A missing column counts as "not removed" and is not added to the required schema.
- Claimed means: another readable Codex playset stores the ID. A stored ID is a link only when it is live and unclaimed.
- No push and no pull request.

## Review Focus

- A choice sent after the matching launcher playset was deleted: a new playset is created, nothing fails (Task 3).
- A damaged playset file while applying another one: the apply works (Task 3).
- A launcher `createdOn` that is text or empty: the dialog leaves the date out instead of showing "Invalid Date" (Task 4).
- A playset file with a number or a list as the ID: it reads as no ID (Task 1).
- Two launcher playsets with the same name: both are offered, neither is picked silently (Tasks 2 and 4).

---

### Task 1: Store the ID

**Files:**
- Modify: `stellaris_codex/model/types.py`, `stellaris_codex/playsets/store.py`, `stellaris_codex/playsets/paradox_sync.py` (`import_from_sqlite`), `stellaris_codex/api/routers/playsets.py` (`import_paradox_playset`)
- Test: `tests/test_playsets_sync.py`, `tests/test_launcher_identity_api.py` (new)

**Interfaces:**
- Produces: `Playset.launcher_playset_id: str | None = None` (last field); `PlaysetStore.claimed_launcher_ids(self, except_slug: str) -> set[str]`; `import_from_sqlite` fills the ID in.

- [ ] **Step 1: Write the failing tests**
  - `test_launcher_id_round_trips_and_ignores_bad_values`: saved `"p1"` loads as `"p1"`; a missing key, `5`, `[]` and `""` in the file load as `None`.
  - `test_restore_snapshot_keeps_launcher_id`.
  - `test_claimed_launcher_ids_skips_self_and_damaged_files`.
  - `test_import_links_only_the_first_copy`: the first import through the API has `launcher_playset_id == "ps-1"`, a second import of the same launcher playset has `None`.
  - `test_clone_and_put_do_not_set_the_launcher_id`: a clone has `None`; `PUT` with `launcher_playset_id` leaves the stored value alone.
- [ ] **Step 2:** Run both files. Expected: the new tests fail because the field does not exist.
- [ ] **Step 3:** Implement. The import route clears the ID when it is in `claimed_launcher_ids(ps.slug)`. The first-start import runs only when no playset exists, so it has nothing to clear.
- [ ] **Step 4:** Run both files. Expected: pass.
- [ ] **Step 5:** Commit `feat: store the launcher playset id on playsets`.

### Task 2: Match by ID in the launcher sync

**Files:**
- Modify: `stellaris_codex/playsets/paradox_sync.py`, `stellaris_codex/playsets/__init__.py`
- Test: `tests/test_playsets_sync.py`

**Interfaces:**
- Consumes: `Playset.launcher_playset_id`.
- Produces:
  - `find_launcher_playset(playset: Playset, user_dir: Path, claimed_ids: Collection[str]) -> tuple[str | None, list[dict[str, Any]]]`: the linked ID and `[]`, or `None` and the matches, oldest first, each `{"id": str, "mod_count": int, "created_on": Any}`.
  - `apply_playset_to_paradox(playset, user_dir, force_check_processes=True, *, launcher_playset_id: str | None = None)`; the result's `playset_id` is the row that was written.

- [ ] **Step 1: Write the failing tests**
  - `test_find_launcher_playset`: linked; linked while another playset claims it; stored ID gone; row with `isRemoved = 1`; row with `state = 'removedByUser'`; two matches in order; a claimed match left out; missing database gives `(None, [])`.
  - `test_apply_without_id_leaves_same_name_playset_alone`: applying "Old" without an ID leaves the `p1` mods and creates a second "Old".
  - `test_apply_with_id_updates_and_renames_that_playset`: applying "Renamed" with `p1` renames `p1`, and the number of playsets stays the same.
  - `test_apply_with_removed_id_creates_a_playset`.
  - Change `test_apply_preserves_existing_created_on_and_reports_unregistered_mods` to pass `launcher_playset_id="p1"`.
- [ ] **Step 2:** Run the file. Expected: the new tests fail.
- [ ] **Step 3:** Implement. One helper reads the live rows and is used by both functions; in apply it runs inside the transaction.
- [ ] **Step 4:** Run the file. Expected: pass.
- [ ] **Step 5:** Commit `feat: match the launcher playset by id`.

### Task 3: Ask on Apply, never on Resume Campaign

**Files:**
- Modify: `stellaris_codex/api/routers/playsets.py`, `stellaris_codex/api/routers/saves.py`, `stellaris_codex/api/deps.py`, `stellaris_codex/api/schemas.py`
- Test: `tests/test_launcher_identity_api.py`

**Interfaces:**
- Consumes: Task 1 and Task 2.
- Produces: `ApplyPlaysetRequest(launcher_choice: str | None = None)` as an optional body; `ApplyPlaysetResponse.launcher_matches: list[LauncherPlaysetMatch] = []` with `id: str`, `mod_count: int`, `created_on: Any = None`; `remember_launcher_playset(state, ps, apply_result) -> None` in `deps.py`, which saves the ID and adds a warning to `apply_result["warnings"]` when saving fails.

- [ ] **Step 1: Write the failing tests**
  - `test_apply_asks_and_changes_nothing`: `applied` is false, one match with ID `ps-1`, and the bytes of every file under the user folder and `playsets/` are the same as before.
  - `test_apply_use_existing_then_never_asks_again`.
  - `test_apply_new_keeps_the_existing_playset`.
  - `test_apply_with_outdated_choice`: an unknown ID asks again; when the match is gone, a playset is created.
  - `test_same_name_playsets_get_their_own_launcher_playset`, including two files that hold the same ID.
  - `test_rename_carries_over`.
  - `test_failed_id_save_is_a_warning`.
  - `test_damaged_playset_file_does_not_block_apply`.
  - `test_resume_never_asks_and_remembers_the_id`: the start of the game fails the first time, the second resume succeeds, one launcher playset was added in total, and the first run's warning text comes from the spec.
- [ ] **Step 2:** Run the file. Expected: the new tests fail.
- [ ] **Step 3:** Implement. In the Apply route the decision comes after the second running-process check and before `enforce_links_and_save`. `SchemaMismatchError` from it gives 422. In the resume route the ID is saved right after `apply_playset_to_paradox` returns. Warning texts: `Created a separate launcher playset, because Codex does not know whether it created the existing one named "<name>".` and `Codex could not remember which launcher playset belongs to "<name>" (<error>).`
- [ ] **Step 4:** Run the whole suite. Expected: pass.
- [ ] **Step 5:** Commit `feat: ask before taking over a launcher playset by name`.

### Task 4: The dialog

**Files:**
- Create: `web/src/components/LauncherPlaysetDialog.tsx`
- Modify: `web/src/api/types.ts`, `web/src/api/client.ts`, `web/src/App.tsx`
- Test: `web/src/__tests__/App.test.tsx`

**Interfaces:**
- Consumes: `launcher_matches` and `launcher_choice` from Task 3.
- Produces: `api.applyPlayset(slug: string, launcherChoice?: string)`; `LauncherPlaysetDialog({ playsetName, matches, onChoose, onClose })`.

- [ ] **Step 1: Write the failing tests:** the dialog opens for two matches and shows no success message; "Use existing" sends that match's ID; "Create a separate playset" sends `"new"`; Cancel sends nothing; an unreadable date is left out.
- [ ] **Step 2:** Run `npm test --prefix web`. Expected: the new tests fail.
- [ ] **Step 3:** Implement with `ModalShell` and the copy in spec section 3.3.
- [ ] **Step 4:** Run the web tests and lint. Expected: pass.
- [ ] **Step 5:** Commit `feat: launcher playset dialog`.

### Task 5: Docs and bundle

**Files:**
- Modify: `CHANGELOG.md`, `docs/steam-changenotes.md`, `README.md` ("Safe Paradox Launcher Sync"), step 6 of "Apply to Paradox" in `docs/specs/2026-12-13-stellaris-codex-core-design.md`, `stellaris_codex/static/`

- [ ] **Step 1:** Update the documents.
- [ ] **Step 2:** Run `npm run build --prefix web`, then ruff, pytest, web lint and web tests. Expected: all pass. Do not run pytest during the build.
- [ ] **Step 3:** Commit `docs: launcher playset identity`.
