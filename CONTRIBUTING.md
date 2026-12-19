# Contributing to Codex: Stellaris

Contributions, bug reports, and real-game override rule verifications are very welcome!

## Development Setup

```bash
git clone https://github.com/ozzifan/codex-stellaris.git
cd codex-stellaris
pip install -e ".[dev]"
```

For frontend changes (`web/`), you will also need Node.js 20+:

```bash
cd web
npm ci
```

## Running Checks

Before opening a pull request, run:

```bash
ruff check stellaris_codex tests
pytest -v
```

> **Note for API tests:** Because the server enforces a `Host` header allowlist against DNS rebinding, construct FastAPI `TestClient` instances with `TestClient(app, base_url="http://127.0.0.1:8765")` rather than Starlette's default `http://testserver`.

If you modified anything under `web/`, you **must** run the frontend tests, type-check, and rebuild the committed static bundle in `stellaris_codex/static/`:

```bash
cd web
npm run lint
npm test
npx tsc --noEmit
npm run build
```

CI verifies that `stellaris_codex/static/` matches a fresh `npm run build` (`git diff --exit-code stellaris_codex/static`).

## Keeping the Documentation Current

Every pull request updates the documentation for what it changes:

- **`CHANGELOG.md`:** add a line under `## [Unreleased]` for each user-facing change (new features, changed behaviour, fixes, removed options). Releases are drafted from this file.
- **`README.md`:** update it when you add or change a feature, a safety note, a CLI option, or a file or folder Codex reads or writes. If the README needs no change, say so in the pull request description.

The automated pull request review checks both.

When the version is bumped for a release, that pull request also renames `## [Unreleased]` in [`docs/steam-changenotes.md`](docs/steam-changenotes.md) to the new version and updates its short Steam Workshop note to match the CHANGELOG. The **Draft release** workflow refuses to run without it.

## Real-Game Testing & Override Rules

If you have *Stellaris* installed and want to help verify engine edge cases (such as `replace_path` recursion, case-sensitivity on Windows/Linux/macOS, `localisation/<lang>/replace` precedence, or `launcher-v2.sqlite` schema updates), see the `Override Rule Check` issue template or run:

```bash
codex-stellaris --check
codex-stellaris --validate
```

## AI-Assisted Pull Requests

AI-assisted contributions are welcome provided you have reviewed, understood, and tested the changes yourself, and every check above passes.

The project's own features are built with AI help through a fixed process: a reviewed spec and plan, a draft PR, then a final-acceptance review before the PR is marked ready. See [docs/review-process.md](docs/review-process.md).

## Automated Triage and Reviews

New issues are labelled by Claude, and pull requests from maintainers get an automated Claude review. These are suggestions; a maintainer makes the decisions. How it works, and how releases are drafted: [docs/maintainer-automation.md](docs/maintainer-automation.md).
