"""The `edited-tests` hook in real pushes to a local bare remote. Needs uv and PyYAML, as CI has:
python3 -m unittest discover tests"""

import os
import re
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).parents[1]
ENV = {k: v for k, v in os.environ.items() if k not in ("VIRTUAL_ENV", "GIT_DIR")} | {
    "GIT_CONFIG_GLOBAL": os.devnull,
    "GIT_CONFIG_SYSTEM": os.devnull,
    **{f"GIT_{who}_NAME": "test" for who in ("AUTHOR", "COMMITTER")},
    **{f"GIT_{who}_EMAIL": "test@example.invalid" for who in ("AUTHOR", "COMMITTER")},
}
PASS = "def test_it():\n    pass\n"
FAIL = "def test_it():\n    assert False\n"
NETWORK = "import pytest\n\n\n@pytest.mark.network\ndef test_it():\n    assert False\n"
# Fails if git's variables for the hook reach the tests.
USES_GIT = "import os\n\n\ndef test_it():\n    assert 'GIT_DIR' not in os.environ\n"
PROJECT = """[project]
name = "made-up"
version = "0"
requires-python = ">=3.11"
[dependency-groups]
dev = ["pytest==9.2.0"]
[tool.pytest.ini_options]
filterwarnings = ["error"]  # the strictest a repo can be: pytest-picked's own warning must not refuse a push
testpaths = ["tests"]
markers = ["network"]
"""


def run(command, folder, check=True):
    r = subprocess.run(command, cwd=folder, env=ENV, capture_output=True, text=True)
    if check and r.returncode:
        raise AssertionError(f"{command}: {r.stdout}{r.stderr}")
    return r


def write(folder, files):
    for name, text in files.items():
        path = Path(folder, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)


class EditedTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.made = Path(tmp.name, "made")
        hook = yaml.safe_load((ROOT / ".pre-commit-hooks.yaml").read_text())[0]
        hook |= {"entry": str(ROOT / hook["entry"]), "args": ["-m", "not network"]}
        other = {"id": "other", "name": "no stages", "entry": "false", "language": "system"}
        config = {
            "default_install_hook_types": ["pre-commit", "pre-push"],
            "default_stages": ["pre-commit"],  # without it `other` would run, and fail, at each push
            "repos": [{"repo": "local", "hooks": [hook, other]}],
        }
        write(cls.made, {".pre-commit-config.yaml": yaml.safe_dump(config), "pyproject.toml": PROJECT})
        write(cls.made, {".gitignore": ".venv\n__pycache__\n.pytest_cache\n"})
        # Broken on main and edited by nobody: a push that runs it is refused.
        write(cls.made, {"tests/test_untouched.py": FAIL, "tests/test_old.py": PASS, "tests/test_gone.py": PASS})
        run(["uv", "lock", "-q"], cls.made)
        for command in (["init", "-qb", "main"], ["add", "-A"], ["commit", "-qm", "base"]):
            run(["git", *command], cls.made)

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.remote, self.repo = Path(tmp.name, "remote.git"), Path(tmp.name, "repo")
        run(["git", "clone", "-q", "--bare", str(self.made), str(self.remote)], tmp.name)
        run(["git", "clone", "-q", str(self.remote), str(self.repo)], tmp.name)
        run(["uvx", "pre-commit@4.6.0", "install"], self.repo)
        run(["git", "switch", "-qc", "change"], self.repo)

    def push(self, files=None, repo=None):
        repo = repo or self.repo
        write(repo, files or {})
        run(["git", "add", "-A"], repo)
        run(["git", "commit", "-qm", "change", "--allow-empty", "--no-verify"], repo)  # the push is under test
        return run(["git", "push", "origin", "HEAD"], repo, check=False)

    def assertPushes(self, result):
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def assertRefused(self, result, name):
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(name, result.stdout + result.stderr)

    def test_a_plugin_with_another_checksum_is_refused(self):
        text = (ROOT / "edited-tests" / "edited_tests.sh").read_text()
        wrong, found = re.subn(r"sha256:[0-9a-f]{64}", "sha256:" + "0" * 64, text)
        self.assertEqual(found, 1)
        script = self.repo.parent / "wrong.sh"
        script.write_text(wrong)
        write(self.repo, {"app.py": "x = 1\n"})
        result = run(["bash", str(script)], self.repo, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("sha256", result.stderr)
        self.assertNotIn("test session", result.stdout)

    def test_no_edited_test_passes(self):
        self.assertPushes(self.push({"app.py": "x = 1\n"}))

    def test_a_good_edited_test_passes(self):
        self.assertPushes(self.push({"tests/test_old.py": PASS + "\n# edited\n", "tests/test_a new.py": PASS}))

    def test_a_name_that_is_not_ascii_is_run(self):
        self.assertRefused(self.push({"tests/test_é.py": FAIL}), "test_é.py::test_it")

    def test_a_failing_edited_test_refuses_the_push(self):
        self.assertRefused(self.push({"tests/test_a new.py": FAIL}), "test_a new.py")

    def test_args_reach_pytest(self):
        self.assertPushes(self.push({"tests/test_net.py": NETWORK}))

    def test_a_deleted_test_is_not_run(self):
        Path(self.repo, "tests/test_gone.py").unlink()
        self.assertPushes(self.push())

    def test_a_renamed_test_is_run_even_with_a_space_in_its_name(self):
        Path(self.repo, "tests/test_old.py").rename(self.repo / "tests/test_now broken.py")
        write(self.repo, {"tests/test_now broken.py": PASS})  # the same text, so git sees a rename
        self.assertPushes(self.push())
        Path(self.repo, "tests/test_untouched.py").rename(self.repo / "tests/test_still broken.py")
        self.assertRefused(self.push(), "test_still broken.py")

    def test_what_main_changed_since_is_not_run(self):
        run(["git", "switch", "-q", "main"], self.repo)
        write(self.repo, {"tests/test_untouched.py": PASS})  # this branch still has the broken one
        run(["git", "commit", "-qam", "later", "--no-verify"], self.repo)
        run(["git", "push", "-q", "--no-verify", "origin", "main"], self.repo)
        run(["git", "switch", "-q", "change"], self.repo)
        self.assertPushes(self.push({"tests/test_mine.py": PASS}))

    def test_a_second_worktree_keeps_gits_variables_from_the_tests(self):
        other = self.repo.parent / "other"
        run(["git", "worktree", "add", "-qb", "second", str(other)], self.repo)
        self.assertPushes(self.push({"tests/test_env.py": USES_GIT}, other))
        self.assertRefused(self.push({"tests/test_b.py": FAIL}, other), "test_b.py")
        self.assertPushes(self.push({"app.py": "x = 1\n"}))  # the first worktree's branch has its own edits


if __name__ == "__main__":
    unittest.main()
