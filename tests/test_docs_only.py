"""The rule in docs-only/docs_only.sh, on real merge commits. Standard library only: python3 -m unittest discover tests"""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "docs-only" / "docs_only.sh"
ENV = {
    **os.environ,
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    **{f"GIT_{who}_{what}": "test@example.invalid" for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")},
}

DOCS = {
    "a doc at the top": "echo x >> README.md",
    "instructions for agents": "echo x > AGENTS.md",
    "a new doc in a new folder": "mkdir docs/new && echo x > docs/new/page.md",
    "a runbook": "mkdir runbook && echo x > runbook/restart.md",
    "the pull request template": "mkdir .github && echo x > .github/pull_request_template.md",
    "a deleted doc": "git rm -q docs/a.md",
    "a renamed doc": "git mv docs/a.md docs/b.md",
}
CODE = {
    "code": "echo x >> app.py",
    "a doc and code": "echo x >> README.md && echo x >> app.py",
    "code moved into docs": "git mv app.py docs/app.md",
    "a doc moved into code": "git mv docs/a.md app.md.py",
    "a prompt": "mkdir src && echo x > src/prompt.md",
    "a workflow": "mkdir -p .github/workflows && echo x > .github/workflows/ci.yml",
    "an issue template": "mkdir -p .github/ISSUE_TEMPLATE && echo x > .github/ISSUE_TEMPLATE/bug.md",
    "an image in docs": "echo x > docs/a.png",
    "code whose name looks like a doc": "echo x > README.md.py",
    "a name with a line break": "echo x > $'docs/a.md\\nb.py'",
    "a folder named like docs": "mkdir mydocs && echo x > mydocs/a.md",
    "nothing": "true",
}


def run(command: str, folder: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(["bash", "-euc", command], cwd=folder, env=ENV, capture_output=True, text=True)


class DocsOnly(unittest.TestCase):
    def answer(self, change: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as folder:
            made = run(
                "git init -qb main; mkdir docs; seq 20 > app.py; seq 30 50 > docs/a.md; echo r > README.md; git add -A;"
                f"git commit -qm base; git switch -qc change; {change}; git add -A; git commit -qm change --allow-empty;"
                "git switch -q main; echo later > other.py; git add -A; git commit -qm later;"
                "git merge -q --no-ff -m merge change",
                folder,
            )
            self.assertEqual(made.returncode, 0, made.stderr)
            return run(str(SCRIPT), folder)

    def test_docs_skip_the_tests(self) -> None:
        for name, change in DOCS.items():
            with self.subTest(name):
                self.assertEqual(self.answer(change).stdout, "false\n")

    def test_anything_else_runs_them(self) -> None:
        for name, change in CODE.items():
            with self.subTest(name):
                self.assertEqual(self.answer(change).stdout, "true\n")

    def test_no_answer_without_a_merge_commit(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            run("git init -qb main; echo r > README.md; git add -A; git commit -qm only", folder)
            result = run(str(SCRIPT), folder)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(result.stdout, "")


if __name__ == "__main__":
    unittest.main()
