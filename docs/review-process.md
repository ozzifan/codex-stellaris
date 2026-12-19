# How Features Are Built and Reviewed

Codex: Stellaris is written with AI help. This page describes how a feature
goes from idea to merge. Anyone (or any AI session) working on the project
should follow it. Releases are covered in
[`maintainer-automation.md`](maintainer-automation.md).

## Who does what

| Role | Who | Does |
|---|---|---|
| Maintainer | **ozzifan** | Decides what gets built, answers design questions, marks PRs ready, merges, publishes releases |
| Author | **Gemini 4 Neon** | Writes the spec, plan and code; runs its own review when the build is complete. Pushes from the maintainer's GitHub account |
| Plan reviewer | **GLM 5.4** | Reviews every spec and plan before implementation starts |
| Final-acceptance reviewer | **Claude** | Reviews the finished build against the plan before the PR is marked ready; also makes smaller fixes in its own PRs when asked |
| Automated review | Claude PR Review workflow | Runs when a PR is opened or marked ready (it skips drafts, bot PRs, and commits a bot such as `@claude` pushes) |

## The steps

1. **Spec and plan.** The author writes the design in
   `docs/specs/<date>-<feature>-design.md` and the step-by-step plan in
   `docs/plans/<date>-<feature>.md`.
2. **Plan review.** GLM reviews both. The author revises them until the
   maintainer is satisfied. Keep GLM's review notes, either in the PR
   description or as a file alongside the plan, so the final-acceptance
   reviewer can read them.
3. **Build.** The author implements the plan on a branch, with tests and the
   documentation updates `CLAUDE.md` requires (CHANGELOG, and the README where
   affected), then runs its own review.
4. **Draft PR.** The author opens the PR **as a draft**:
   - CI runs on drafts, so the review starts with the Linux and Windows results;
   - the automated review waits until the PR is ready;
   - GitHub won't merge a draft.
5. **Final-acceptance review** (below). The reviewer posts its findings as one
   comment on the draft PR.
6. **Fixes.** The author fixes the findings on the same branch. The reviewer
   re-checks the fixes if the maintainer asks.
7. **Ready and merge.** The maintainer marks the PR ready. The automated review
   runs, CI must be green (the "Protect main" ruleset requires all five
   checks), and the maintainer merges.

## Final-acceptance review

**Read first:** the spec, the plan and GLM's notes. Then the code and the CI
results.

**Check:**

- **The build matches the plan.** Note anything that was added, dropped or
  changed. If the code and the plan disagree, say which one looks right and why.
- **Safety of the user's files.** Anything that writes to the Paradox launcher
  files (`launcher-v2.sqlite`, `dlc_load.json`), the `mod` folder or playsets
  keeps:
  - the backups;
  - the running-process guard (refuse while Stellaris or the launcher is
    running);
  - read-only mode.
- **Nothing reaches the launcher without the user asking.** Codex-only
  actions (creating, merging or activating a playset) must not write to the
  launcher files. Only **Apply to Paradox** does.
- **Playset rules:**
  - each mod appears only once per playset (saving a duplicate `registry_id`
    gives HTTP 400);
  - slugs are validated and new ones don't clash with existing playsets;
  - snapshots and Undo cover anything that changes a playset;
  - the per-playset triage data (`playsets/.triage/<slug>.json`) is handled
    when playsets are created, copied, imported or deleted.
- **Paths** work on Windows (including UNC paths) and Linux.
- **Concurrency:** long work doesn't hold `state._lock` longer than it needs
  to, and nothing reads shared state half-way through an update.
- **Tests:** they would fail if the feature broke, including the failure cases.
- **Docs:** CHANGELOG under `[Unreleased]`, and the README where affected (or
  the PR says why not).

**Write up each finding for the author.** Don't change the code; the author
fixes it in its own workflow. Give:

- **where** it is (`file:line`);
- **what goes wrong**, with a concrete example (inputs, then the wrong result);
- **how serious** it is: *blocking* (data loss, wrong writes, broken feature),
  *should fix* (a real bug with limited impact), or *minor*;
- **a suggested fix.**

Post them as one comment on the draft PR, most serious first. End with what
was checked and found fine, so the maintainer can see the coverage.

## Testing against a real game

Use a **copy** of the Stellaris user folder, never the real one:

```bash
codex-stellaris --user-dir <copy of the Stellaris user folder> --data-root <empty test folder> --no-open
```

- Codex keeps its playsets, patches and backups in its data root, which is
  the folder it is started from unless `--data-root` says otherwise. If the
  maintainer runs Codex from the repository clone, that clone holds real
  playsets: tests need their own `--data-root`.
- `--check` and `--validate` are read-only and safe on real folders.
- On Windows, make sure you copy the folder the launcher really uses. If
  OneDrive has taken over Documents, there can be a stale copy under
  `OneDrive\Documents`. The real one has recent dates on `launcher-v2.sqlite`
  and `logs\`, and `codex-stellaris --check` prints it as "User dir".
