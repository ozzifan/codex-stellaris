# Notes for Claude

Codex: Stellaris is an unofficial mod manager and Clausewitz conflict inspector
for Stellaris: a Python 3.11+ FastAPI backend (`stellaris_codex/`) with a
React/TypeScript frontend (`web/`) whose built bundle is committed in
`stellaris_codex/static/`. Read `ARCHITECTURE.md` before larger changes and
`CONTRIBUTING.md` for the full checklist.

## Checks (CI runs all of these on Linux and Windows)

- `ruff check stellaris_codex tests`
- `pytest`
- If anything under `web/` changed: `npm run lint --prefix web`,
  `npm test --prefix web`, then `npm run build --prefix web` (this also
  type-checks) and commit the rebuilt `stellaris_codex/static/`. CI fails if
  the committed bundle differs from a fresh build.

## Conventions

- The display name is "Codex: Stellaris". The command is `codex-stellaris` and
  the Python package is `stellaris_codex`.
- Anything that writes to the user's Paradox launcher files, `mod` folder or
  playsets must keep the backup and running-process safeguards, and needs tests.
- Paths must work on Windows (including UNC paths) and Linux.
- Keep the documentation current in the same pull request as the change:
  - add a line under `## [Unreleased]` in `CHANGELOG.md` for every user-facing
    change (new features, changed behaviour, fixes, removed options);
  - update `README.md` when a feature, safety note, CLI option, or a file or
    folder Codex reads or writes changes. If nothing in the README is affected,
    say so in the pull request description.
- A version-bump pull request also renames `## [Unreleased]` in
  `docs/steam-changenotes.md` to the new version and makes that short Steam note
  (Steam formatting tags, plain player-facing words) match the CHANGELOG.
- Work on a branch and open a pull request; never push to `main`. Under Project
  Supervisor, or when the maintainer asks for a local merge, do not push or open
  a pull request.

How features are planned, built and reviewed (roles, the supervised and manual PR paths, the
final-acceptance review checklist, safe real-game testing) is in
`docs/review-process.md`. When asked for a final-acceptance review, follow it:
read the spec, plan and plan-review notes first, and write findings up for the
author instead of changing the code.

Maintainer automation (triage, reviews, releases) is described in
`docs/maintainer-automation.md`.
