# shared-ci

CI steps and a git hook that several of jtouley's repos share, kept in one place so they can't drift apart.

## docs-only

Skips the tests of a pull request that changes nothing but docs: Markdown files at the top of a repo or in `docs/`,
`runbook/` or `.github/`. The rule is in [docs_only.sh](docs-only/docs_only.sh).

```yaml
jobs:
  changes:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    continue-on-error: true # no answer: the tests run
    outputs:
      code: ${{ github.event_name != 'pull_request' || steps.docs.outputs.code }} # never skipped on main
    steps:
      - id: docs
        uses: jtouley/shared-ci/docs-only@main

  test:
    needs: changes
    if: ${{ !cancelled() && needs.changes.outputs.code != 'false' }}
```

If the shared step breaks or is missing, the tests run. A final job that checks the others should accept a skipped test
job only when `needs.changes.outputs.code` is `false`.

A test that keeps private names out of docs belongs in the lint job, or a docs-only pull request skips it.

Repos follow `main`, so a change here reaches them on their next run. That is meant for the owner's own repos; anyone
else should pin a commit.

## reviews

Sets the commit status `Reviews` on a pull request, so GitHub shows whether it has its reviews, whoever or whatever
merges it. Green when it has them; pending, with the reason, when not.

Post a PR review or comment as an owner, member or collaborator. Use the full commit SHA (required on forks).
One initial review is required, two for workflows, actions, rulesets, hooks or the review checker itself, and two
over 600 changed lines (added plus removed) or 3,000 files. Lock files don't count towards the lines, nor does what
the base branch's root `.gitattributes` marks `linguist-generated`.
Two means two reviewers working in parallel, not two rounds: both post, then one final check covers their blockers.
For size alone the second posts as `area tests`.
A clean review on the current head needs no second read. For example:

```text
Reviewed: general <sha>, must fix: 0
```

For each blocker, give a unique ID (one uppercase letter and a positive number) and a description on its own line.
The count must match. Reserve those lines for blockers. An area review can use a different letter:

```text
Reviewed: area security <sha>, must fix: 1
S1: The guard accepts a missing header.
```

After fixes, have the reviewer check the delta. One clean final on the current head must cover every blocker across
all reviews, including any raised in an earlier final. Cite the regression test or explain why automation is impractical.

```text
Reviewed: final <head sha>, must fix: 0
Resolved S1: test_missing_header now fails on the old revision and passes on the fix.
```

A final never fills an initial review slot. A new head, including a merge commit, needs a fresh final if the
initial reviews are older. Reviews of commits no longer on the branch lose credit but retain their blockers.
Keep the PR in draft until reviewers are done. GitHub statuses update asynchronously.
The check reads declarations, not the meaning of a fix or its evidence. GitHub review timestamps reflect submission,
so post a new review for new findings. Use a new final after editing blockers.
If a fix failed or brought a new blocker, the final says `must fix: <count>` and lists those IDs; a later clean final
clears them.

**Rollout.** Start using the counted headers before upgrading. On open PRs edit old `Reviewed:` lines to include
counts and IDs. Missing or malformed declarations stay pending when rechecked. The shared action runs on the next
workflow event, so trigger a fresh check on open PRs before merging. No consumer workflow changes are needed.

To add it, copy [reviews.yml](.github/workflows/reviews.yml) to the same path on the default branch, and create a
label `merge-anyway`.

To require it: Settings, Rules, Rulesets, a ruleset for the default branch, "Require status checks to pass", add
`Reviews` with GitHub Actions as its source. It can be picked once it has run. A private repo on the free plan shows
the status but can't require it.

The owner's override is the label `merge-anyway`: the status turns green and says so, and stays green while the label
is on. A label can't prove who set it: agents that use the owner's account can add it too. Likewise the check counts
posts and can't tell who wrote them, and a pull request that edits workflows can set a status itself. It stops
forgetting, not cheating.

Pull requests with the same head share one status. Forks and Dependabot get a read-only token, so their pull
requests have no status, which blocks where it is required, until the owner comments, for example with the review
line. On a pull request from a fork, a new comment is what re-runs the check.

## edited-tests

A pre-commit hook that, at each push, runs only the test files edited on the branch since it left `origin/main`. In
`.pre-commit-config.yaml`:

```yaml
default_install_hook_types: [pre-commit, pre-push]
default_stages: [pre-commit]
repos:
  - repo: https://github.com/jtouley/shared-ci
    rev: <full commit SHA on main>
    hooks:
      - id: edited-tests
        args: [-m, not network] # optional: added to pytest
```

Then run `pre-commit install` in each clone, existing ones again; its worktrees share it. The repo needs uv and a
committed `uv.lock`, which the hook leaves as it is, but not pytest-picked in its dependencies.

`default_stages` keeps other hooks from running again at each push. A hook whose own definition names the push stage
ignores it (in `pre-commit-hooks` v6.0.0: `check-added-large-files`, `check-executables-have-shebangs`,
`check-shebang-scripts-are-executable`, `destroyed-symlinks`, `end-of-file-fixer`, `trailing-whitespace`): give it
`stages: [pre-commit]`.

It doesn't catch a break in a test nobody edited, or from a changed `conftest.py` or data file alone. CI runs every
test. It tests the files as checked out, and has no time limit.
