# shared-ci

CI steps that several of jtouley's repos share, kept in one place so they can't drift apart, and one hook for coding
agents.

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

## merge-guard

A Claude Code `PreToolUse` hook that refuses to merge a pull request until its reviews are posted on it: one,
whatever its size, or two when it changes a workflow or action, a ruleset or a hook. It looks only at tool calls that send a merge, in jtouley's repos, and lets everything else pass. If it can't
check a merge (offline, no `gh`), it refuses that merge and says so; the owner can always merge. It stops an agent
forgetting, not cheating: it counts posts and commits and can't tell who really wrote a review. It also doesn't see:

- a merge sent from a script file, through `eval` or backticks, or with its whole address in a variable. An address
  that still ends in `/pulls/N/merge`, such as `$REPO/pulls/3/merge`, is refused until it is written out;
- commits pushed after auto-merge was switched on;
- what a merge commit changed after the last review, conflict fixes included.

A merge that doesn't name its repo, such as a bare `gh pr merge 3`, is refused until it does, whoever owns the repo.

The review rules an agent works under can ask for more reviews than this script checks.

A review is a PR review or comment by the owner or a collaborator whose first line is `Reviewed: general <sha>`,
`Reviewed: area <name> <sha>` or `Reviewed: final <sha>`. [mergegate.py](merge-guard/mergegate.py) holds the rule. To
ask before merging:

```sh
python3 -I ~/.claude/hooks/mergegate.py check OWNER/REPO NUMBER
```

It needs Python 3.8 or later and a signed-in `gh`. It runs in sessions that may hold secrets, so never follow `main`:
pin a commit and check the file's checksum.

```sh
mkdir -p ~/.claude/hooks
curl -fsSL -o ~/.claude/hooks/mergegate.py \
  https://raw.githubusercontent.com/jtouley/shared-ci/<commit sha>/merge-guard/mergegate.py
echo "<sha256>  $HOME/.claude/hooks/mergegate.py" | sha256sum -c || rm ~/.claude/hooks/mergegate.py
```

Then add this entry to `hooks.PreToolUse` in `~/.claude/settings.json`. It does nothing when the file is missing.

```json
{
  "matcher": "Bash|mcp__.*(merge_pull_request|auto_merge).*",
  "hooks": [
    {
      "type": "command",
      "command": "test ! -f \"$HOME/.claude/hooks/mergegate.py\" || python3 -I \"$HOME/.claude/hooks/mergegate.py\" hook"
    }
  ]
}
```
