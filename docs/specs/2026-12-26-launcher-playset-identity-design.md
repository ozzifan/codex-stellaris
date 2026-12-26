# Stable Identity for the Launcher Playset — Design Specification

**Date:** 2026-12-26
**Feature Slug:** `launcher-playset-identity`
**Workflow Kind:** `feature`
**Parent Project:** Codex: Stellaris (`stellaris_codex`)
**Proposal:** SC-P01 (approved 2026-12-26)
**Status:** approved by the maintainer on 2026-12-26

---

## 1. Goal & Scope

**Apply to Paradox** finds its playset in `launcher-v2.sqlite` by name (`apply_playset_to_paradox` in `stellaris_codex/playsets/paradox_sync.py`) and replaces that playset's mod list. So:

- a playset the user made by hand in the launcher loses its mod list when a Codex playset has the same name;
- two Codex playsets with the same name overwrite each other in the launcher;
- renaming a playset in Codex leaves the old launcher playset behind and creates a second one.

Codex will remember which launcher playset belongs to each Codex playset, and will ask before it takes over one that only shares the name.

**Non-goals**

- No migration. Codex cannot tell which existing launcher playsets it created, so each one is settled by the question on its first Apply.
- Deleting a Codex playset still leaves its launcher playset in place.
- No screen for viewing or changing the link.
- `dlc_load.json`, the backups, the running-process checks and the mod list that is written stay as they are.

---

## 2. Approaches Considered

| Approach | Summary | Trade-offs |
|---|---|---|
| **A. Remember the ID, ask once when only the name matches (Selected by the maintainer)** | The first Apply asks whether to use the existing launcher playset or create a separate one. Later Applies use the stored ID. | Never overwrites a handmade playset silently. Costs one question per matching playset and a small dialog. |
| B. Remember the ID, reuse by name once | The first Apply takes over the matching playset without asking. | Smallest change, but a handmade playset can still be overwritten on that first Apply. Rejected. |
| C. Always create a new launcher playset when no ID is stored | Never touches an existing playset. | Leaves a duplicate of every playset Codex created before this change. Rejected for Apply; used for Resume Campaign, which cannot stop to ask (3.4). |

---

## 3. Detailed Design

### 3.1 Stored ID

Add `launcher_playset_id: str | None = None` as the **last** field of `Playset` (`model/types.py`), saved in `playsets/<slug>.json`. A missing or non-string value reads as `None`, so existing files keep working.

| Action | Stored ID |
|---|---|
| Apply or Resume Campaign | Set to the launcher playset that was written |
| Import from the launcher database (Import dialog, and the first-start import) | Set, unless another Codex playset already holds that ID. `import_from_sqlite` always fills it in; its two callers clear it when it is claimed |
| Rename, edit, restore a snapshot | Kept |
| Clone, merge, new campaign playset, import from JSON, a Steam collection or `dlc_load.json` | Empty |

`PUT /api/playsets/{slug}` does not accept the field. Snapshots do not store it; `restore_snapshot` copies it from the current playset.

### 3.2 Choosing the launcher playset

A launcher playset is **live** when its row exists and carries neither removal marker the launcher has: `isRemoved` set, or `state` equal to `'removedByUser'`. Neither column joins the required schema; a missing column counts as "not removed".

A launcher playset is **claimed** when another readable Codex playset stores its ID. A stored ID counts as a **link** only when it is live and not claimed by another playset. This covers a playset file copied by hand: the first of the two to be applied gets its own launcher playset, and the other keeps the link.

| Linked? | Live, unclaimed launcher playsets with the same name | Apply | Resume Campaign |
|---|---|---|---|
| Yes | Any | Use the linked one | Use the linked one |
| No (no ID, or the linked one was deleted) | None | Create | Create |
| No | One or more | **Ask** | Create, and say so in a warning |

Names are compared exactly, as today. When the linked playset is used, its name is set to the Codex name. A rename in Codex therefore carries over, and a rename made in the launcher is undone by the next Apply.

The launcher database has no unique rule on names (checked in a real database on 2026-12-26), so a separate playset may share the name.

### 3.3 Asking (Apply)

`POST /api/playsets/{slug}/apply` gains an optional body: `{"launcher_choice": "<launcher playset id>" | "new"}`.

1. After the running-process check, and **before** links are enforced, backups are made or anything is written, the route works out the table above.
2. If the answer is **Ask** and there is no valid choice, it returns `200` with `applied: false`, `enabled_count: 0` and `launcher_matches`: `id`, `mod_count` and `created_on` for each match. Nothing has been changed. Asking uses none of the 10 rolling backups.
3. The web app shows the dialog and sends the same request again with the choice.
4. The second request works everything out again. A choice that is no longer in the list leads to a new question, or to creating a playset if no match is left. A choice sent for a linked playset is ignored.

Only the resulting ID is stored, not the answer itself.

Dialog, built on the existing `ModalShell`:

```text
Use the existing launcher playset?

The Paradox Launcher already has a playset named "My Playset".
Codex does not know whether it created it.

( Use existing: 285 mods, created 12 Dec 2026 )
  Replaces its mod list with this playset. A backup is made first.
( Create a separate playset )
  Leaves the existing one alone. The launcher will list two
  playsets with this name.

                                                    [ Cancel ]
```

With several matches there is one "Use existing" button for each. Cancel changes nothing, and the next Apply asks again. `mod_count` counts every mod listed in the launcher playset, enabled or not, as `list_sqlite_playsets` does today.

### 3.4 Resume Campaign

Resume Campaign restores, applies and launches in one step, so it never asks. When it creates a playset although the name matches, it adds a warning to its existing `warnings` list: `Created a separate launcher playset, because Codex does not know whether it created the existing one named "<name>".`

### 3.5 Code shape

- A function in `paradox_sync.py` works out the table: it takes the playset, the user folder and the claimed IDs, and returns the linked ID or the list of matches. It only reads. It raises `SchemaMismatchError` like the rest of the module, and returns "no link, no matches" when the database is missing.
- `apply_playset_to_paradox` gains a keyword-only `launcher_playset_id: str | None = None`. It writes to that row, or creates one when it is `None` or no longer live. **It no longer looks anything up by name.**
- Both callers (`apply_playset` in `api/routers/playsets.py` and the resume route in `api/routers/saves.py`) collect the claimed IDs from `store.list_playsets()` under the existing lock, and save the returned `playset_id` straight after the apply returns, without creating a snapshot or changing `updated_at`. When there is no launcher database, the stored ID is left alone. For Resume Campaign this means the ID is kept even if a later step, such as starting the game, fails.
- If saving the ID fails after a successful apply, the apply still counts as done and a warning says that Codex could not remember the launcher playset. The next Apply then asks; the next Resume Campaign, which cannot ask, creates another launcher playset.

Stellaris Advisor imports `import_from_sqlite`, `get_paradox_process_status` and two error classes from this module. Their signatures do not change, and it does not call the apply function.

---

## 4. Risks

- **Not verified:** which removal marker the launcher sets when a playset is deleted, or whether it deletes the row. The design accepts all three, and the manual check covers it.
- **Not verified:** how the Paradox Launcher displays two playsets with the same name. The manual check in section 5 covers it.
- **Resume Campaign before the first Apply** creates a same-name launcher playset for a playset that Codex wrote before this change. Applying each playset once first avoids it. The old one can be deleted in the launcher.
- **A damaged Codex playset file** claims nothing while it is unreadable, so its launcher playset can appear in the question. It is never taken without an answer.
- **Going back to an older Codex version** brings back matching by name, and that version drops the stored ID when it saves a playset.

---

## 5. Verification Plan

- **Backend (`tests/test_playsets_sync.py`, `tests/test_api.py`, `tests/test_saves_api.py`):**
  - every row of the tables in 3.1 and 3.2, including a removed playset, several matches, a database without `isRemoved`, and two Codex playsets holding the same ID;
  - asking changes nothing: `launcher-v2.sqlite`, `dlc_load.json`, the playset file and the list of backups stay the same;
  - "use existing", "new", and a choice that is no longer valid;
  - two same-name Codex playsets end up with separate launcher playsets, and a rename updates the linked one;
  - Resume Campaign stores the ID, so resuming twice does not create two playsets, also when starting the game failed the first time;
  - a failed ID save still reports the apply, with a warning;
  - `test_apply_preserves_existing_created_on_and_reports_unregistered_mods` relies on the name match and passes the ID instead.
- **Frontend (`App.test.tsx`):** the dialog appears for `launcher_matches`, each button sends the right choice, and Cancel sends nothing and shows no success message.
- **Checks:** `ruff check stellaris_codex tests`, `pytest`, web lint, tests and build, with the rebuilt `stellaris_codex/static/` committed.
- **Manual check by the maintainer, with the game and launcher closed for each Apply:** apply a playset whose name matches, choose "Create a separate playset", open the launcher and confirm that both are listed and the old one is unchanged. Then rename it in Codex, apply again and confirm that the launcher shows the new name. Last, delete that playset in the launcher, apply again and confirm that a new one appears.
- **Docs:** `CHANGELOG.md`, the "Safe Paradox Launcher Sync" part of `README.md`, `docs/steam-changenotes.md`, and step 6 of "Apply to Paradox" in `docs/specs/2026-12-13-stellaris-codex-core-design.md`, which specifies the name match.
