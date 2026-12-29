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
