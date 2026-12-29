#!/usr/bin/env bash
# Prints false when a pull request changes nothing but docs, and true when it changes anything else or nothing at all.
# Runs on GitHub's merge commit: its first parent is the branch the pull request goes into.
set -euo pipefail

# The rule, in this one place. Docs are Markdown files at the top of a repo or in docs/, runbook/ or .github/.
docs='^(docs/.+|runbook/.+|\.github/[^/]+|[^/]+)\.md$'

# Without renames, a moved file counts under both names. A name with odd characters comes in quotes, so it counts as code.
changed="$(git diff --name-only --no-renames HEAD^1 HEAD)"
others="$(grep -vE "$docs" <<< "$changed" || [ $? -eq 1 ])"

if [ -n "$changed" ] && [ -z "$others" ]; then
  echo "Only docs changed, so the tests can be skipped." >&2
  echo false
else
  echo "Not only docs, so the tests run:" >&2
  printf '%s\n' "${others:-nothing changed}" >&2
  echo true
fi
