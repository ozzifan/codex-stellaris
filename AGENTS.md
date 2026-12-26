# Notes for AI agents

Codex: Stellaris is a mod manager and conflict inspector for Stellaris: a Python
backend (`stellaris_codex/`) and a React frontend (`web/`). Read these first:

- [`CONTRIBUTING.md`](CONTRIBUTING.md): setup, the checks to run, and the
  documentation every change must update.
- [`docs/review-process.md`](docs/review-process.md): how features are planned,
  built and reviewed, the safety rules for the user's files, and how to test
  against a real game.
- [`ARCHITECTURE.md`](ARCHITECTURE.md): before larger changes.

Two rules that are not in those files:

- **Names:** the display name is "Codex: Stellaris", the command is
  `codex-stellaris` and the Python package is `stellaris_codex`.
- **Branches:** work on a branch and commit there; never commit or push to
  `main` directly.
  - Under Project Supervisor, do not push or open pull requests: it does both.
  - Otherwise open a pull request, unless the maintainer asks for a local merge.
    Then leave the branch unpushed and wait for the maintainer to accept it.
