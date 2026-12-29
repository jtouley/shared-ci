# For every coding agent

Repos follow this one's `main` live: a change here reaches all of them on their next CI run. So:

- Change a rule only when the owner asked for it, with a test for what it should and shouldn't match.
- Keep every failure safe. A shared check that breaks must make the tests run, never skip them or block a merge.
- Keep what is here to CI steps that several repos use. Nothing of one repo's, and nothing private: this repo is public.

Then read the shared working agreement, `rules/AGENTS.md` in the private repo jtouley/playbook, and use its `skills/` for
reviews and fixes. It isn't on the web: use
`gh api repos/jtouley/playbook/contents/<path> -H 'Accept: application/vnd.github.raw'`, or attach the repo. If you can't
read it, say so and follow the rules above.
