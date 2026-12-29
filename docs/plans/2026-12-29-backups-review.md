# Backups design — plan-review notes

**Spec:** [`docs/specs/2026-12-29-backups-design.md`](../specs/2026-12-29-backups-design.md)
**Plan:** [`docs/plans/2026-12-29-backups.md`](2026-12-29-backups.md)
**Review:** 2026-12-29, of the first draft of the spec, against `main` at `6a5126e` (same source as `v0.1.0-beta.9`). The reviewer measured a real data folder and ran SQLite experiments. They changed nothing in the repo.

The reviewer found the design sound, with no data loss as written, but asked for one revision pass. Each finding and what the spec does about it:

| # | Finding | Outcome |
| --- | --- | --- |
| 1 | The trigger point was unspecified, and `--read-only` doesn't exist. Workshop sync runs in the `CodexState` constructor, which about 85 test apps build | Taken. The trigger moves to the CLI and tray server entry points before `create_app`. The read-only references now point to `--check`/`--validate` never starting the server |
| 2 | No locking rule: the delete route holds `state._lock`, and reading playsets unlocked can break Windows saves | Taken. The recycle copy runs under the lock; a manual backup holds the lock only while copying Codex files |
| 3 | The hand-restore steps go wrong: the slug is stored inside the JSON, triage is inherited by slug, and a stale WAL file sits next to a restored DB | Taken. A new "Restoring by hand" section and `README.txt` cover all three |
| 4 | The recycle-bin endpoints were missing, and deleting inside a user path needs strict validation | Taken. Two DELETE routes added, with a name regex, a listed-entry check and a direct-child check |
| 5 | The "first backup is missing" notice could never be cleared | Taken. A manual backup clears it |
| 6 | "Only ever reads the user folder" is false for WAL-mode DBs (`-wal`/`-shm` appear) | Taken. The wording is corrected, `mode=ro` is kept without `immutable=1`, and a test pins it |
| 7 | Same-second names collide (`WinError 183`), and the CLI isn't covered by the tray mutex | Taken. Microsecond stamps, `mkdir(exist_ok=False)`, numeric suffix on collision, cleanup limited to Codex's own names |
| 8 | The location needs normalisation and a writability probe | Taken |
| 9 | `POST /api/backups/open` cited a non-existent precedent | Taken. Uses the shutdown/restart loopback guard and `system_dll_search()`, and is listed in `SECURITY.md` |
| 10 | Contents and sizes: the DB is about 7% of the backup, `mod/*.mod` is missing, and `codex_patches/` is called rebuildable | Taken. Measured sizes added, top-level `.mod` descriptors included, patches wording fixed (recipes deferred) |
| 11 | `backups/workshop_sync/` stays in the data folder and rotates its own root | Taken. Stated, and a chosen folder can't be the Workshop store |
| 12 | Step 2 only rescues the default folder | Taken. Stated as harmless |
| Minor | The summary implied a tray entry to the window | Taken. The tray gets Open Backup Folder only; a deep link is out of scope |
| Minor | Readiness gate | Taken. `/api/backups*` is exempt |
| Minor | Documentation list (`.gitignore`, README lines, release-notes template, Workshop page text, steam-changenotes has no `[Unreleased]`) | Taken |
| Minor | "Same way as Apply" wording | Taken. Now points to `validate/baseline.py` |
| Minor | Internal rollbacks bypass the bin | Taken. Stated |

Open questions, as the reviewer suggested and the spec now records: no cap on manual backups; show the recycle-bin count and size without a warning; no `codex_patches/` backup in this version.

Not verified by the reviewer: a truly hot journal after a launcher crash; whether patch recipes alone rebuild a patch; macOS and Linux behaviour.

## Build review (PR 57, at `92dae38`)

The reviewer checked the build against this spec on Windows, with real-size copies of the maintainer's data (first run 1.45 s, 8.8 MB, database intact). They found nothing blocking. Each finding and what was done:

| # | Finding | Outcome |
| --- | --- | --- |
| 1 | A first-run backup was recorded even when `launcher-v2.sqlite` couldn't be copied, so it was never retried | Fixed. A copy failure of an existing database now fails the whole backup |
| 2 | Every start resolved and walked the backup folder before checking the record (21 s per start on an unreachable share); the delete route resolved it under the lock | Fixed. A recorded first run returns before touching any folder; the missing check moved to `GET /api/backups`; the delete route resolves the folder before taking the lock |
| 3 | A failed first run never reached the Backups window (plan step 3 not built) | Fixed. The outcome is kept per data folder and returned as `first_run_outcome`; the window shows the failure. Plan step 3 updated to match |
| 4 | Tray Open Backup Folder raised when the folder didn't exist yet | Fixed. It creates the folder and logs instead of raising; new test |
| 5 | The `--check` test couldn't fail under the autouse stub | Fixed. It installs a spy and asserts it was never called, for `--check` and `--validate` |
| Minor | README lists missing `backups/` and `backup_settings.json` | Fixed (uninstall note, moving from a source copy, `--data-root` row) |
| Minor | README restore step had the wrong path inside a dated backup | Fixed |
| Minor | Loopback constant duplicated | Fixed. Imported from the system router |
| Minor | Missing files not shown in the window | Fixed |
| Minor | "First backup missing" shown during a fallback | Fixed. Not flagged while the saved folder is unavailable |
| Minor | Settings read-modify-write race | Fixed. `update_settings()` under one lock |
| Minor | Cache folder accepted as a backup folder | Fixed. Refused |
| Minor | Per-start folder walk | Removed by #2 |

Found while fixing #3, outside this PR's scope: Codex fails to start when `launcher-v2.sqlite` is damaged, because the first-playset import doesn't catch `sqlite3.DatabaseError` (`playsets/paradox_sync.py`, called from `api/state.py`). It's reported separately.

## Second build review (PR 57, at `3356074`)

Verdict: ready to merge, nothing blocking.

| # | Finding | Outcome |
| --- | --- | --- |
| 1 | The "first backup is missing" notice ignored `last_manual_backup`, so it came back after a manual backup followed by a change of backup folder | Fixed. The last manual backup counts while its folder exists. If it is gone too, the notice shows, because no known backup is left |
| Minor 1 | `os.access` doesn't see Windows folder permissions, so a saved folder that later loses write permission doesn't trigger the fallback | Not taken. A real check would write a test file every time the folder is looked up. The backup or playset delete stops with a clear error instead, and nothing is lost |
| Minor 2 | The default folder was compared without normalizing the paths | Fixed. `same_folder()` is used in both places |
| Minor 3 | The tray opens the folder with `user_dir=None` | Not taken. It only opens a folder; saving a location and making backups both enforce the rule |
