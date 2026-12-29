# Automatic and Manual Backups — Design Specification

**Date:** 2026-12-29 (revised the same day after the design review)
**Feature Slug:** `backups`
**Project:** Codex: Stellaris (`stellaris_codex`, repository `ozzifan/codex-stellaris`)
**Status:** revised after the design review and again after the build review (see the review notes)
**Target:** the version after 0.1.0-beta.9
**Review notes:** [`docs/plans/2026-12-29-backups-review.md`](../plans/2026-12-29-backups-review.md)

## Context for reviewers

Codex: Stellaris is an unofficial mod manager and conflict inspector for the game Stellaris: a Python 3.11+ FastAPI backend (`stellaris_codex/`) with a React/TypeScript web UI (`web/`). It runs from source on Windows, macOS and Linux, and as a per-user Windows installer that starts in the system tray.

When you press **Apply**, Codex writes the chosen playset into two Paradox Launcher files in the Stellaris user folder: `launcher-v2.sqlite` (the launcher's SQLite database) and `dlc_load.json`. Workshop sync also writes `mod/ugc_<id>.mod` descriptor files there on startup. Codex keeps its own playsets as JSON files in its data folder. The beta release notes ask players to make their own copy of those launcher files and any playsets they care about before first use. This design makes Codex take those backups itself.

The maintainer has decided:

1. The automatic backup runs only once. A source (CLI) copy uses its own folder and the installed app uses the user's profile folder.
2. A manual **Back up now** button writes to a dated subfolder of the backup folder.
3. Deleted playsets go into one shared, named recycle-bin folder in the backup folder, not into the dated subfolders.

Restoring from inside the app is deliberately left for later.

## Summary

Codex makes three kinds of backup, all kept in one backup folder outside the Stellaris user folder. The folder defaults to `backups` inside Codex's own data folder and can be changed in a new **Backups** window, which opens from the top bar's power menu. Codex has no settings page yet, so this window is the first such screen.

- **First-run backup:** taken once, automatically, the first time Codex starts its server and finds that it has never made one.
- **Back up now:** a button that makes a new dated backup whenever it is pressed.
- **Recycle bin:** a playset deleted from the UI is moved into one shared `recycle-bin` folder instead of being erased.

You restore by copying files back by hand. Every backup folder holds a `README.txt` with exact steps.

## What Codex backs up today

The launcher files are only backed up when you press Apply, and those backups sit next to the originals (state of `main` at 0.1.0-beta.9).

| What | When it is copied | Where the copy goes | How many kept |
| --- | --- | --- | --- |
| `launcher-v2.sqlite`, `dlc_load.json` | Just before each Apply (`playsets/paradox_sync.py`) | Stellaris user folder, as `.codex.orig.bak` plus dated `.codex.<time>.bak` | 1 original + newest 10 |
| Workshop `ugc_<id>.mod` files | Before a sync changes or removes one (`formats/workshop_sync.py`) | `<data folder>/backups/workshop_sync/<time>/` | Newest 10 folders |
| Codex playsets | Before each edit, as undo snapshots (`playsets/store.py`) | `<data folder>/playsets/.snapshots/<slug>/` | Capped per playset |
| A deleted Codex playset | Never: `delete_playset` also removes its snapshots, and the route removes its triage file | — | — |

The gaps this design closes: nothing is copied until the first Apply; the launcher backups live beside the originals, so losing that folder loses both; and a deleted playset can't be recovered.

## Where backups go

By default, backups go in a `backups` folder inside Codex's data folder, with no question asked on first run. Codex picks its data folder with `resolve_data_root` in `env.py`, so a source (CLI) copy keeps its data in its own folder and the installed app keeps it in the user profile.

| How Codex is run | Default backup folder |
| --- | --- |
| Source copy on any system (started from the repository folder) | `<repository folder>/backups/` |
| Installed app on Windows | `%LOCALAPPDATA%\StellarisCodex\backups\` |
| macOS (source) | `~/Library/Application Support/StellarisCodex/backups/` |
| Linux (source) | `~/.local/share/stellaris-codex/backups/`, or `$XDG_DATA_HOME/stellaris-codex/backups/` when that variable is set |
| Started with `--data-root <folder>` | `<folder>/backups/` |

The macOS and Linux folders follow each system's usual place for app data ([Apple](https://developer.apple.com/library/archive/documentation/FileManagement/Conceptual/FileSystemProgrammingGuide/FileSystemOverview/FileSystemOverview.html), [XDG Base Directory spec](https://specifications.freedesktop.org/basedir-spec/latest/)). Both are hidden by default, so Codex adds **Open Backup Folder** to the Backups window and to the tray menu.

`<data folder>/backups/workshop_sync/` stays where it is whatever folder is chosen. It is Workshop sync's own rotating store (it deletes all but its newest 10 subfolders), so it must not share a folder with user backups. When the chosen folder is the default, the two live side by side and never touch each other's entries.

Why a default instead of asking on first run: the installed app can start in the tray without opening a window, so a question could hold up startup or be missed; and a backup that waits for an answer is never made if the window is closed.

### Changing the folder

- The Backups window has a **Backup folder** field for a typed or pasted path, with **Save**, **Use default** and **Open Backup Folder**. A web page can't open the system folder picker and hand back a path, so there is no Browse button.
- The path is normalised before use: surrounding quotes are stripped (Windows "Copy as path" adds them), `~` and environment variables (`%VAR%`, `$VAR`) are expanded, and the result must be absolute. A relative path is refused rather than resolved against the process's working folder.
- It is refused when it is inside the Stellaris user folder (which includes its `mod` folder), Codex's `playsets` folder (which every backup copies), its cache folder (which can be cleared), or the Workshop sync store. It is checked for writability by creating the folder if needed and writing then deleting a probe file. A refused path is reported with the reason.
- The choice is saved as `backup_dir` in a new `<data folder>/backup_settings.json` (written with `atomic_write_json`), not in `active_playset.json`, which lives in the cache folder and can be cleared. It takes effect immediately. Every change to this file is a load-change-save under one lock, so two browser tabs can't lose each other's keys.
- Existing backups are not moved. The response, and the window, say where the old ones are.
- If a saved folder is later missing and can't be created, or isn't writable, that run falls back to the default folder and shows a notice. The saved choice is kept.

## Backup folder layout

Every backup, first-run or manual, has the same layout. Folder names use UTC with microseconds and contain no `:` (Windows forbids it).

```
<backup folder>/
  20261229T101500123456Z_first-run/
    README.txt                   how to restore by hand
    manifest.json
    stellaris-user/
      launcher-v2.sqlite
      dlc_load.json
      mod/                       top-level *.mod descriptors only
    codex/
      playsets/                  every playset, plus .snapshots/ and .triage/
      mod_records.json
      campaign_records.json
  20261230T091200654321Z_manual/
    ...
  recycle-bin/
    20261231T080000000000Z_my-playset/
      entry.json
      playsets/my-playset.json
      playsets/.snapshots/my-playset/...
      playsets/.triage/my-playset.json
```

What is copied, and how:

- **`launcher-v2.sqlite`** is copied with SQLite's online backup API (`sqlite3.Connection.backup`), which makes a consistent copy even while the launcher has the database open ([SQLite backup API](https://sqlite.org/backup.html)). The source is opened with a read-only URI (`file:...?mode=ro`, `uri=True`), as `validate/baseline.py` already does. It is not opened with `immutable=1`, which would be unsafe while the launcher writes. If the database is busy, Codex retries three times, one second apart. If the file exists but still can't be copied, the whole backup fails (nothing is kept or recorded), so the first run is retried at the next start and **Back up now** reports the reason. A file that simply doesn't exist is only listed as missing. (Apply opens the database read-write. This backup does not.)
- **`dlc_load.json`**, the top-level `mod/*.mod` descriptors, and Codex's own files are copied with `shutil.copy2`. Files that don't exist are listed as missing in the manifest. The descriptors are included because Workshop sync rewrites them at startup and they can carry hand-edits.
- Left out: the cache, logs, `backups/` itself, and `codex_patches/`. Patches can be large (56 MB in one real data folder). Backing up only their recipes (`patch.json` and `extract.json`) is a possible later addition, once it is confirmed that the recipes alone can rebuild a patch.
- **Typical size**, measured on one real setup with 351 mods and 12 launcher playsets: about 8.6 MB. `playsets/.snapshots` is 4.2 MB, `playsets/.triage` 3.1 MB, `launcher-v2.sqlite` 0.63 MB, the record files 0.27 MB, and descriptors 64 KB. Codex's own files are most of the size.
- **`manifest.json`** records the format version, Codex version, reason (`first-run` or `manual`), creation time, the source folders, and for each file its relative path, size and SHA-256. It also lists the missing files and any warnings.
- The folder is first created as `<name>.partial` with `mkdir(exist_ok=False)`, filled, then renamed to `<name>`. If the name is taken (two backups in the same microsecond, or two Codex processes sharing a data folder), Codex adds a `-2`, `-3` suffix and tries again. A crash never leaves something that looks like a finished backup. Codex removes leftover `.partial` folders on start, but only those whose names match its own pattern.

### What the original files see

Codex never writes to, renames or deletes the originals. One side effect remains: when `launcher-v2.sqlite` is in WAL journal mode, SQLite itself can create `launcher-v2.sqlite-wal` and `-shm` files beside it while it is open, even read-only. These are normal SQLite working files, which the launcher creates too. On the reviewer's machine the database was in the default `delete` mode, so nothing was created. A test pins this behaviour.

## First-run backup

Codex makes one backup the first time it starts its server and has never recorded a first-run backup. After that it never runs automatically again.

Where it is triggered: from the two server entry points, after paths are resolved and before `create_app` (`cli.py` `_run_cli` server path; `tray.py` `main` after the single-instance check). It is not in the `CodexState` constructor, because that constructor runs Workshop sync and the first-playset import, and the test suite builds it about 85 times with fixture folders. `--check` and `--validate` never start the server, so they never make a backup. The tray's `--smoke` check doesn't either.

Steps:

1. Read `first_run_backup` (time and folder) from `backup_settings.json`. If it is there, return at once without touching the backup folder: a saved folder on a network host that is switched off can take about 20 seconds to answer, which must not delay every start.
2. If it is missing, look in the backup folder for an existing `*_first-run` folder (lost settings file). If one is found, record it and skip. When the settings file is lost, `backup_dir` is lost with it, so this only finds backups in the default folder. A user with a custom folder then gets a second first-run backup in the default one. That is harmless.
3. If no Stellaris user folder was found, skip without recording, so a later start with a working setup still makes one.
4. Otherwise make the backup and record it. If it fails, nothing is recorded and it is tried on the next start.
5. If the recorded folder no longer exists, don't remake it. `GET /api/backups` (not startup) notices this, and the Backups window shows: "Your first backup is missing. Press Back up now to make a new one." A successful manual backup clears the notice by recording `last_manual_backup`, and it stays cleared while that backup exists, even after the backup folder is changed. The notice shows only when the first-run folder is missing, the last manual backup is missing or was never made, no backup exists in the current folder, and the saved folder isn't temporarily unavailable (during a fallback its backups simply can't be seen).

Each start's outcome (made, already recorded, skipped, or failed with the reason) is kept in memory for that process, and the Backups window shows a failure: "The automatic first backup failed when Codex started: <reason>." The backup runs synchronously before the server starts. That takes about one second for the measured 8.6 MB. A failure is logged, and the warning appears in the Backups window. It never stops Codex from starting.

## Back up now

**Back up now** in the Backups window makes a new `<UTC time>_manual` folder with the same contents as the first-run backup. Codex never deletes manual backups on its own, and the window shows each backup's size and the total.

- **Locking:** Codex's own files are copied while holding `state._lock`, because on Windows a playset save fails while another handle has the file open. The lock is released before the launcher database is copied and before hashing. The two Stellaris user-folder steps don't touch Codex state.
- **While indexing:** `/api/backups` and its sub-paths are exempt from the readiness gate, so backups work while Codex is indexing or after an index error.
- **While the launcher or game is open:** allowed, because the backup only reads the originals.

## Recycle bin for deleted playsets

Deleting a playset from the UI moves it into `<backup folder>/recycle-bin/<UTC time>_<slug>/` instead of erasing it. The recycle bin sits beside the dated backups, not inside them.

- **Entry contents:** the playset's `.json`, its `.snapshots/<slug>/` folder and its `.triage/<slug>.json`, under the same relative paths. `entry.json` records the name, slug, mod count, deletion time and Codex version.
- **Order in `DELETE /api/playsets/{slug}`:** the backup folder is resolved before taking `state._lock` (an unreachable saved folder could otherwise hold the lock for seconds, and falls back to the default instead); then, under the lock as today, copy into a `.partial` entry, rename it into place, then run today's steps (triage first, then the playset). If the copy fails, nothing is deleted and the request returns 500 with the reason. The copy is small (about 22 KB plus snapshots), so holding the lock is acceptable, even on a network folder.
- **Not recycled:** the internal rollbacks that call `delete_playset` directly when creating or importing a playset fails (`routers/playsets.py`, `routers/saves.py`). Those remove a playset that was just created and never seen.
- **Managing it:** the Backups window lists entries (name, deleted time, size), with **Delete forever** per entry and **Empty recycle bin**, each behind a confirmation. Codex never empties the bin by itself.
- **Read-only mode:** deleting is already refused (through the triage store's read-only flag), so nothing changes.

## Restoring by hand

Every backup's `README.txt`, and the README section, give these steps. Close Codex and the Paradox Launcher first.

- **Launcher files:** copy `stellaris-user/launcher-v2.sqlite` and `dlc_load.json` back into the Stellaris user folder. First delete any `launcher-v2.sqlite-wal` and `launcher-v2.sqlite-shm` there. A stale WAL file next to a restored database can corrupt it or undo the restore.
- **Descriptors:** copy any wanted files from `stellaris-user/mod/` back into `<user folder>/mod/`.
- **A playset from a backup or the recycle bin:** copy `playsets/<slug>.json` back into `<data folder>/playsets/` under the same file name, and its `.snapshots/<slug>/` and `.triage/<slug>.json` alongside, only if no playset with that slug exists now. Don't rename the file: the slug is also stored inside it, and a file whose name doesn't match its slug misbehaves. Also, a triage file is picked up by whichever playset has that slug.

## API

New router `stellaris_codex/api/routers/backups.py`. All logic lives in a new module, `stellaris_codex/backups.py`, which the API, the CLI and the tray share.

| Method and path | What it does |
| --- | --- |
| `GET /api/backups` | Folder in use, default folder, whether it is the default, any fallback notice, the first-run record, the "first backup missing" flag, the list of backups (name, reason, created, size, warnings) and recycle-bin entries |
| `POST /api/backups` | Make a manual backup; returns its name, folder, size and warnings |
| `PUT /api/backups/location` | Body `{"path": string or null}`; null means use default. Normalises, validates, probes and saves; returns the same payload as `GET` |
| `POST /api/backups/open` | Open the backup folder in the file manager. Loopback clients only, using the same guard as shutdown and restart; on Windows wrapped in `system_dll_search()` |
| `DELETE /api/backups/recycle-bin/{entry}` | Delete one recycle-bin entry forever |
| `DELETE /api/backups/recycle-bin` | Empty the recycle bin |

The entry name must match `^\d{8}T\d{12}Z_[a-z0-9][a-z0-9_-]*(-\d+)?$` and must be one of the folders currently listed. Its resolved path must be a direct child of `recycle-bin/`. Anything else returns 400 or 404, so these routes can never delete outside the recycle bin. The CSRF guard and Host allowlist cover the new routes automatically. `SECURITY.md` lists the new open-folder endpoint beside the others that start local programs.

## Safety rules for the builder

- The new code never writes to the Stellaris user folder. It writes only inside the backup folder and `backup_settings.json`. The recycle bin changes nothing else about how a playset is deleted.
- Paths use `pathlib` and must work on Windows (including UNC paths such as `\\server\share\backups`) and Linux.
- The existing Apply backups (`.codex.orig.bak` plus 10 rolling) and the running-process checks are unchanged.

## Tests

`tests/test_backups.py`, `tests/test_backups_api.py`, plus web tests:

- The first run makes exactly one backup and a second start makes none. A failed backup is retried. With no user folder, nothing is recorded.
- An existing `*_first-run` folder is detected when the settings file is missing.
- A missing recorded backup sets the notice. A manual backup clears it.
- The SQLite copy includes WAL-committed rows while another connection holds the database open in WAL mode, and the source file's bytes are unchanged.
- `.partial` folders are never listed and are cleaned on start; non-matching folders are left alone. Same-name collisions get a suffix.
- Location: quotes are stripped, `~` and environment variables are expanded, a relative path is refused, the user folder, its `mod` folder and their children are refused, an unwritable folder is refused, and it takes effect at once.
- Deleting a playset fills the recycle bin with its json, snapshots and triage. If the copy fails, nothing is deleted.
- Recycle-bin deletion refuses invalid and traversal names (`..`, absolute paths, names that aren't listed).
- `POST /api/backups/open` refuses non-loopback clients.
- Backup routes answer while indexing.
- Clearing the cache folder doesn't trigger a second first-run backup or reset the folder.
- CLI: `--check` makes no backup. The server path calls the first-run backup before `create_app`.
- Web: the power menu opens the Backups window; Back up now shows progress and the result; Empty recycle bin and Delete forever ask for confirmation.

## Documentation in the same pull request

- `CHANGELOG.md` `[Unreleased]`: the first-run backup, the Backups window and Back up now, the recycle bin, and Open Backup Folder in the tray.
- `README.md`: the safety note at the top (`README.md:16`), Where Codex Keeps Its Data, the list of stored data, the tray menu, and a Restoring a backup section.
- `docs/steam-changenotes.md`: add a new `[Unreleased]` section with a short player-facing note.
- The "make your own copy" advice in `README.md:16`, `.github/release-notes-template.md` and `workshop/page-description.txt` is reworded: Codex now makes a first backup for you, and for betas a copy of your own is still a good idea.
- `.gitignore`: add `/backup_settings.json` (`/backups/` is already there).
- `SECURITY.md`: the new open-folder endpoint.

## Out of scope

- Restoring from inside the app (backups, recycle bin or Apply backups).
- Scheduled or per-version automatic backups.
- A general Settings page; the Backups window can move into one later.
- Backing up `codex_patches/` or its recipes, the cache or logs.
- Zipping backups; plain folders are easier to restore by hand.
- A tray item that opens the Backups window. A `?view=` deep link could be added later.

## Decisions on the open questions

1. Manual backups are not capped. At about 9 MB each, the size column is enough.
2. The recycle bin shows its count and size, with no warning threshold.
3. `codex_patches/` is not backed up in this version.

## Alternatives considered

| Option | Why not chosen |
| --- | --- |
| Ask for a backup folder on first run and remember it | Can block or be missed when the tray app starts without a window |
| Put backups in the Stellaris user folder | Lost together with the originals; the launcher or cloud sync may touch them |
| Rely on the existing Apply backups only | Nothing is copied before the first Apply, and the copies sit beside the originals |
| Trigger the first-run backup in the `CodexState` constructor | Would run in every test app and mixes a startup side effect into state setup |
