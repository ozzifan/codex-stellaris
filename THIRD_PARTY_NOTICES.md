# Third-Party Notices

**Codex: Stellaris** incorporates or depends on the following open-source packages.

## Bundled Frontend Packages (`stellaris_codex/static/`)

| Package | License | Repository |
|---|---|---|
| `react` | MIT | https://github.com/facebook/react |
| `react-dom` | MIT | https://github.com/facebook/react |
| `lucide-react` | ISC | https://github.com/lucide-icons/lucide |

## Python Runtime Dependencies

| Package | License | Repository |
|---|---|---|
| `fastapi` | MIT | https://github.com/fastapi/fastapi |
| `starlette` | BSD-3-Clause | https://github.com/encode/starlette |
| `uvicorn` | BSD-3-Clause | https://github.com/encode/uvicorn |
| `httpx` | BSD-3-Clause | https://github.com/encode/httpx |
| `psutil` | BSD-3-Clause | https://github.com/giampaolo/psutil |

## Repository Automation Scripts (`scripts/`)

| File | Source | License |
|---|---|---|
| `scripts/gh.sh`, `scripts/edit-issue-labels.sh` | [anthropics/claude-code-action](https://github.com/anthropics/claude-code-action) (`scripts/`, commit `5b27949`) | MIT, Copyright (c) 2025 Anthropic, PBC |

These run only inside the repository's GitHub Actions workflows; they are not part of the app.
