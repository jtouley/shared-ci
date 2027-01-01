# shared-ci

CI steps that several of jtouley's repos share, kept in one place so they can't drift apart.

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

A review is a PR review or comment by the owner or a collaborator whose first line is `Reviewed: general <sha>`,
`Reviewed: area <name> <sha>` or `Reviewed: final <sha>`, naming the commit read (the full SHA is best; a fork's
pull request counts no other). One is needed, two when the pull request changes a workflow, action, ruleset or hook.
After a new commit, a review must name the new head; on a branch of the repo itself, merge commits alone don't ask
for that. `health-data-registry`'s own branches are exempt from both. [reviews.py](reviews/reviews.py) holds the
rule.

To add it, copy [reviews.yml](.github/workflows/reviews.yml) to the same path on the default branch, and create a
label `merge-anyway`.

To require it: Settings, Rules, Rulesets, a ruleset for the default branch, "Require status checks to pass", add
`Reviews` with GitHub Actions as its source. It can be picked once it has run. A private repo on the free plan shows
the status but can't require it.

The owner's override is the label `merge-anyway`: the status turns green and says so, and stays green while the label
is on. A label can't prove who set it: agents that use the owner's account can add it too. Likewise the check counts
posts and can't tell who wrote them, and a pull request that edits workflows can set a status itself. It stops
forgetting, not cheating.

It turns green when a review is posted, whatever the review found. So turn on auto-merge only once the fixes are checked.

On a branch of the repo itself it does not see what a merge commit changed, conflict fixes included. Pull requests
with the same head share one status. Forks and Dependabot get a read-only token, so their pull requests have no
status, which blocks where it is required, until the owner comments, for example with the review line.
