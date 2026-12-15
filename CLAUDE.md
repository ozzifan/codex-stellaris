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
- Add a line to `CHANGELOG.md` for user-facing changes.
- Work on a branch and open a pull request; never push to `main`.

Maintainer automation (triage, reviews, releases) is described in
`docs/maintainer-automation.md`.
