# Maintainer automation

This repository uses Claude to help maintain it, through Anthropic's official
[Claude Code GitHub Action](https://github.com/anthropics/claude-code-action).
Claude suggests and drafts; the maintainer publishes. Feature PRs run by the
maintainer's Project Supervisor are merged by it once CI and the Claude review
pass (see [`review-process.md`](review-process.md)); the maintainer merges the rest.

| Workflow | Runs when | What it does | Can it change code? |
|---|---|---|---|
| `claude-issue-triage.yml` | Anyone opens an issue | Adds type, priority and area labels; asks for missing details; points out duplicates | No. It can only label and comment on that one issue |
| `claude-pr-review.yml` | A pull request from someone with write access is opened or updated (not drafts, bot PRs, or commits a bot such as `@claude` pushes) | Posts a review: one HEAD-marked top-level summary comment (listing every blocking finding and ending with `VERDICT: READY`, `NEEDS_FIXES`, or `NEEDS_OWNER`) plus optional inline notes | No. It only comments |
| `claude.yml` | Someone with write access writes `@claude` in an issue or PR | Answers questions; can make changes on a branch and open a PR | Yes, on a branch. It cannot merge |
| `release-draft.yml` | The maintainer presses **Run workflow** | Runs a 3-stage pipeline (`prepare` → `windows-installer` → `draft`): checks the version everywhere and writes release notes + Steam Workshop kit, builds and smoke-tests the Windows installer (`Codex-Stellaris-<version>-Setup.exe` + `SHA256SUMS.txt`), and creates a hidden **draft** release with those files attached | No. It doesn't use Claude, and nothing is published automatically |
| `dependabot.yml` | Once a month (GitHub's Dependabot, not a workflow) | Opens one pull request updating the GitHub Actions the workflows use, when newer versions exist | Only on its own branch. CI runs on it; the maintainer merges. The Claude review skips it, as it skips all bot PRs |

Claude's work is billed to the maintainer's Claude subscription (it shares the
plan's usage limits). GitHub Actions minutes are free for public repositories.

## One-time setup

The three Claude workflows do nothing until this secret exists.

1. **On a computer with [Claude Code](https://code.claude.com/docs) installed**, open a terminal and run:
   ```
   claude setup-token
   ```
   Sign in when the browser opens. The terminal then prints a long token.
   Treat it like a password: don't paste it into chats, issues or files.
2. On GitHub, open the repository, then **Settings** -> **Secrets and variables** -> **Actions**.
3. Press **New repository secret**. Name: `CLAUDE_CODE_OAUTH_TOKEN`. Secret: paste the token. Press **Add secret**.
4. The Claude GitHub App must be installed on the repository (it already is).

The token is tied to the subscription of whoever created it. If the Claude
workflows start failing with an authentication (401) error, create a new token
and replace the secret.

## Labels used by triage

- **Type:** `bug`, `enhancement`, `question`, `documentation`
- **Priority (bugs):** `priority: high`, `priority: medium`, `priority: low`
- **Area:** `area: conflicts`, `area: playsets`, `area: launcher-sync`, `area: patch-builder`, `area: parser`, `area: ui`, `area: catalog`, `area: cli`
- **Status:** `needs-info`, `duplicate`

Triage only uses labels that exist, so renaming or deleting one is safe. Update
the prompt in `claude-issue-triage.yml` if you want it used differently.

## Making a release

1. Bump the version in a pull request: `pyproject.toml` (Python spelling, for
   example `0.1.0b2`), `stellaris_codex/__init__.py`, and `web/package.json` plus
   `web/package-lock.json` (`npm version 0.1.0-beta.2 --no-git-tag-version` in
   `web/`). Add a `## [0.1.0-beta.2] - date` section to `CHANGELOG.md`, and
   rename `## [Unreleased]` in `docs/steam-changenotes.md` to `## [0.1.0-beta.2]`,
   updating the short Steam note to match.
   (You can ask `@claude` in an issue to do this for you.)
2. Merge it.
3. On GitHub: **Actions** -> **Draft release** -> **Run workflow**. Type the version
   (`0.1.0-beta.2`), leave **pre-release** ticked for betas, and press **Run workflow**.
   If anything disagrees, the run fails with a message saying what to fix.
4. Open **Releases**, check the draft (the notes come from
   `.github/release-notes-template.md` plus the CHANGELOG section, and
   `Codex-Stellaris-<version>-Setup.exe` plus `SHA256SUMS.txt` are attached
   automatically), edit if needed, and press **Publish release**. That also
   creates the tag.
5. Whenever you like (not every release needs one), update the Steam Workshop
   item. Open the **Draft release** run (Actions -> Draft release -> the run),
   download **steam-workshop-kit-<version>** under **Artifacts**, unzip it and
   follow its `UPDATE_STEPS.txt`. Then post the Steam notes you haven't posted
   yet from `docs/steam-changenotes.md` on the item's **Change Notes**. If
   `workshop/page-description.txt` changed, the steps also cover updating the
   page text; publish the GitHub release first, because the page links to it.
   Artifacts are kept for 90 days; after that, build the kit locally with
   `python tools/release/build_workshop_kit.py <version> kit-folder`.

You can test the notes locally with
`python tools/release/draft_release_notes.py 0.1.0-beta.2 notes.md`, and build
the Windows installer locally with:

```powershell
python tools/packaging/build_windows_installer.py --version 0.1.0-beta.2
```

Pass `--skip-inno` to build and smoke-test only the PyInstaller + MinGit bundle,
or `--test-installer` to run the silent install/check/uninstall round-trip test
(note that `--test-installer` refuses to run on a machine where Codex: Stellaris
is already installed).

## Safety

- **Triage runs for the public**, so it has the action's "non-write users"
  option turned on. That option is only safe with very narrow permissions, so
  the job can read code and edit issues, nothing else. Claude gets only the
  issue number, and may use only three small scripts in `scripts/`, each
  limited to the triggering issue. It may label at most twice and comment at
  most once per run. `comment-on-issue.sh` also stops it from @-mentioning
  other users.
- **`@claude` and PR reviews only run for people with write access** (the
  action checks this), so strangers can't spend the maintainer's usage. Pull
  requests from forks (outside contributors' copies) are skipped entirely,
  even if a maintainer asks; review those by hand. Enabling Claude on them
  (`allow_fork_prs`) is possible but needs care: read the security notes first.
- **Prompt injection:** someone may write instructions into an issue to try to
  steer Claude. The prompts tell Claude to treat issue text as data, and the
  narrow tools limit what it could do anyway. Still, read what it posts.
- See Anthropic's [security notes for the action](https://github.com/anthropics/claude-code-action/blob/main/docs/security.md).
