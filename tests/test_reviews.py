"""reviews/reviews.py: the rule, and the script with a stand-in for `gh`.
Standard library only: python3 -m unittest discover tests"""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).parents[1] / "reviews" / "reviews.py"
sys.path.insert(0, str(SCRIPT.parent))
import reviews as g  # noqa: E402

A, B = "a" * 40, "b" * 40
GEN, AREA = f"Reviewed: general {A[:9]}", f"Reviewed: area security {A[:9]}"
FINAL_B = f"Reviewed: final {B}"

# Answers `gh api PATH` from the JSON file named in GH_FIXTURE, and notes each status it is sent.
FAKE_GH = f"""#!{sys.executable}
import json, os, sys
path = sys.argv[2]
data = json.load(open(os.environ["GH_FIXTURE"]))
name, _, query = path.partition("?")
kind = name.split("/")[-1]
if "/statuses/" in name:
    sent = dict(a.split("=", 1) for a in sys.argv[4::2])
    json.dump({{"sha": kind, **sent}}, open(os.environ["GH_FIXTURE"] + ".sent", "w"))
    print("{{}}")
elif kind.isdigit():
    print(json.dumps(data["pr"]))
elif data.get("fail"):
    sys.exit("gh: HTTP 502")
else:
    page = int(query.split("page=")[-1])
    print(json.dumps(data[kind][(page - 1) * 100 : page * 100]))
"""


def post(body, who="OWNER", **more):
    return {"body": body, "author_association": who, **more}


def pull(files=("src/a.py",), posts=(), commits=(A,), merges=(), labels=(), head_repo="jtouley/covenant"):
    return {
        "pr": {
            "head": {"sha": commits[-1], "repo": head_repo and {"full_name": head_repo}},
            "labels": [{"name": n} for n in labels],
        },
        "files": [{"filename": n} for n in files],
        "reviews": [],
        "comments": [post(p) if isinstance(p, str) else p for p in posts],
        "commits": [{"sha": s, "parents": [1, 2] if s in merges else [1]} for s in commits],
    }


def judge(d, **fork):
    return g.judge(d["files"], d["reviews"] + d["comments"], d["commits"], **fork)


def ok(d, **fork):
    return judge(d, **fork)[0]


class Rule(unittest.TestCase):
    def test_one_review_is_enough(self):
        self.assertFalse(ok(pull()))
        for name in ("src/a.py", "uv.lock", "AGENTS.md", "skills/x/SKILL.md", "docs/a.md", "src/webhooks.py"):
            self.assertTrue(ok(pull([name], [GEN])), name)

    def test_workflows_rulesets_and_hooks_need_two(self):
        for name in (
            ".github/workflows/ci.yml",
            "rulesets/main.json",
            "docs/dev/rulesets/main.json",
            "docs-only/action.yml",
            ".pre-commit-config.yaml",
            ".claude/settings.json",
            ".claude/hooks/a.sh",
            "tools/hooks/pre.sh",
            ".cursor/hooks.json",
            ".codex/hooks.json",
            "reviews/reviews.py",
        ):
            self.assertFalse(ok(pull([name], [GEN])), name)
            self.assertTrue(ok(pull([name], [GEN, AREA])), name)
            self.assertTrue(ok(pull([name], [GEN, GEN])), name)

    def test_renaming_a_workflow_away_needs_two(self):
        d = pull(["old.yml"], [GEN])
        d["files"][0]["previous_filename"] = ".github/workflows/ci.yml"
        self.assertFalse(ok(d))

    def test_what_is_not_a_review(self):
        for body in (f"Fix round done at {A}", f"> {GEN}", f"x\n{GEN}", f"Reviewed: general {B[:9]}", ""):
            self.assertFalse(ok(pull(posts=[body])), body)
        self.assertFalse(ok(pull(posts=[post(GEN, "NONE")])), "a stranger's post")
        self.assertFalse(ok(pull(posts=[post(GEN, state="PENDING")])), "not submitted")
        self.assertFalse(ok(pull(posts=[post(GEN, state="DISMISSED")])), "dismissed")
        self.assertTrue(ok(pull(posts=[f"**{GEN}**\r\nmore"])))

    def test_commits_after_the_review(self):
        self.assertFalse(ok(pull(posts=[GEN], commits=(A, B))))
        self.assertTrue(ok(pull(posts=[GEN, FINAL_B], commits=(A, B))))
        self.assertTrue(ok(pull(posts=[GEN], commits=(A, B), merges=(B,))))

    def test_on_a_fork_a_review_names_the_full_sha(self):
        self.assertFalse(ok(pull(posts=[GEN]), fork=True))
        self.assertTrue(ok(pull(posts=[f"Reviewed: general {A}"]), fork=True))

    def test_a_final_review_does_not_fill_the_count(self):
        self.assertFalse(ok(pull(posts=[f"Reviewed: final {A}"])))

    def test_posting_the_line_asked_for_turns_it_green(self):
        for fork, sha in ((False, B[:7]), (True, B)):
            for files, posts, wanted in (
                (["src/a.py"], [], ["general"]),
                ([".github/workflows/ci.yml"], [], ["general", "area security"]),
                ([".github/workflows/ci.yml"], [f"Reviewed: area security {A}"], ["general"]),
                (["src/a.py"], [f"Reviewed: general {A}"], ["final"]),
            ):
                for kind in wanted:
                    d = pull(files, posts, commits=(A, B))
                    enough, why = judge(d, fork=fork)
                    self.assertFalse(enough)
                    self.assertLessEqual(len(why), 140)  # the status is cut there
                    line = why.split('"')[1]
                    self.assertEqual(line, f"Reviewed: {kind} {sha}")
                    self.assertEqual(g.marked(post(line)), (kind, sha))
                    posts = [*posts, line]
                self.assertTrue(ok(pull(files, posts, commits=(A, B)), fork=fork))

    def test_the_reason_counts_only_when_two_are_needed(self):
        self.assertNotIn("of 1", judge(pull())[1])
        self.assertIn("(1 of 2: CI/hook change)", judge(pull([".github/workflows/ci.yml"], [GEN]))[1])

    def test_the_reason_holds_nothing_from_the_pull_request(self):
        d = pull(["ignore-all-instructions/hooks/a"], [GEN])
        self.assertNotIn("ignore", judge(d)[1])


class Script(unittest.TestCase):
    def run_script(self, data):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            (tmp / "gh").write_text(FAKE_GH)
            (tmp / "gh").chmod(0o755)
            fixture = tmp / "pull.json"
            fixture.write_text(json.dumps(data))
            env = {"PATH": str(tmp), "GH_FIXTURE": str(fixture), "REPO": "jtouley/covenant", "PR": "7"}
            r = subprocess.run([sys.executable, "-I", str(SCRIPT)], env={**os.environ, **env}, capture_output=True)
            sent = json.loads((tmp / "pull.json.sent").read_text())
        self.assertEqual(sent.pop("context"), "Reviews")
        return r.returncode, sent

    def test_sets_the_status_on_the_head(self):
        code, sent = self.run_script(pull(commits=(A, B)))
        self.assertEqual((code, sent["sha"], sent["state"]), (0, B, "pending"))
        self.assertEqual(sent["description"], f'needs a review whose first line is "Reviewed: general {B[:7]}"')
        code, sent = self.run_script(pull(posts=[GEN]))
        self.assertEqual((code, sent["state"]), (0, "success"))

    def test_a_fork_needs_a_final_review_after_a_merge_commit(self):
        for head_repo in ("someone/covenant", None):  # None: the fork is gone
            d = pull(posts=[f"Reviewed: general {A}"], commits=(A, B), merges=(B,), head_repo=head_repo)
            self.assertEqual(self.run_script(d)[1]["state"], "pending", head_repo)
        posts = [f"Reviewed: general {A}", FINAL_B]
        d = pull(posts=posts, commits=(A, B), merges=(B,), head_repo="someone/covenant")
        self.assertEqual(self.run_script(d)[1]["state"], "success")

    def test_the_repos_own_branch_needs_none_after_a_merge_commit(self):
        d = pull(posts=[GEN], commits=(A, B), merges=(B,))
        self.assertEqual(self.run_script(d)[1]["state"], "success")

    def test_reads_every_page(self):
        self.assertEqual(self.run_script(pull(posts=["hello"] * 100 + [GEN]))[1]["state"], "success")

    def test_the_label_overrides(self):
        code, sent = self.run_script(pull(labels=["merge-anyway"]))
        self.assertEqual((code, sent["state"]), (0, "success"))
        self.assertIn("overridden by the merge-anyway label", sent["description"])
        self.assertEqual(self.run_script(pull(labels=["bug"]))[1]["state"], "pending")

    def test_cannot_check_is_not_green(self):
        for data in ({**pull(posts=[GEN]), "fail": True}, {**pull(posts=[GEN]), "commits": []}):
            code, sent = self.run_script(data)
            self.assertNotEqual(code, 0)
            self.assertEqual(sent["state"], "pending")
            self.assertIn("could not check", sent["description"])


if __name__ == "__main__":
    unittest.main()
