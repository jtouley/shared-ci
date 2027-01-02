#!/usr/bin/env bash
# Runs only the test files edited on this branch, since it left origin/main. Arguments go to pytest.
# In a worktree git gives hooks GIT_DIR and friends: tests that use git would write to this repo through them.
# shellcheck disable=SC2046 # a list of variable names
unset $(git rev-parse --local-env-vars)
base="$(git merge-base origin/main HEAD)" || exit 1
# pytest-picked cuts a renamed file's name at a space and reads a quoted non-ASCII name as it stands: ask git for neither.
export GIT_CONFIG_COUNT=2 GIT_CONFIG_KEY_0=diff.renames GIT_CONFIG_VALUE_0=false GIT_CONFIG_KEY_1=core.quotePath GIT_CONFIG_VALUE_1=false
# pytest-picked warns on every run, which a repo's `filterwarnings = ["error"]` would turn into a crash.
uv run --frozen --with pytest-picked==0.5.1 python -m pytest -W "ignore:Now \`main\`:UserWarning" \
  -q -x --picked --mode=branch --parent-branch="$base" "$@" ||
  [ $? -eq 5 ] # pytest's "no tests": none was edited
