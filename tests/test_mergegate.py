import json, sys, unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parents[1] / "merge-guard"))
import mergegate as g  # noqa: E402

A, B, C = "a" * 40, "b" * 40, "c" * 40

def pr(files, posts, commits=(A,), title="Lake: x", user="o", merges=()):
    return {"pr": {"title": title, "user": {"login": user}},
            "files": [{"filename": n, "additions": k, "deletions": 0} for n, k in files],
            "reviews": [], "comments": [{"body": b, "user": {"type": "User"}} for b in posts],
            "commits": [{"sha": s, "parents": [1, 2] if s in merges else [1]} for s in commits]}

GEN, AREA = f"Reviewed: general {A[:9]}", f"Reviewed: area Data {A[:9]}"

class Rule(unittest.TestCase):
    def ok(self, d, repo="covenant"):
        return g.judge(repo, d)[0]

    def test_sizes(self):
        self.assertTrue(self.ok(pr([("src/a.py", 199)], [GEN])))
        self.assertFalse(self.ok(pr([("src/a.py", 200)], [GEN])))
        self.assertTrue(self.ok(pr([("src/a.py", 200)], [GEN, AREA])))
        self.assertTrue(self.ok(pr([("uv.lock", 900), ("src/a.py", 1)], [GEN])))

    def test_same_area_twice_is_one(self):
        self.assertFalse(self.ok(pr([("src/a.py", 300)], [GEN, GEN])))

    def test_docs_and_triggers(self):
        self.assertTrue(self.ok(pr([("docs/a.md", 900)], [GEN])))
        self.assertFalse(self.ok(pr([(".github/workflows/ci.yml", 1)], [GEN])))

    def test_not_a_review(self):
        for body in ("Fix round done at " + A, "> " + GEN, "x\n" + GEN, f"Reviewed: general {B[:9]}"):
            self.assertFalse(self.ok(pr([("src/a.py", 1)], [body])), body)

    def test_commits_after(self):
        d = [("src/a.py", 1)]
        self.assertFalse(self.ok(pr(d, [GEN], (A, B))))
        self.assertTrue(self.ok(pr(d, [GEN, f"Reviewed: final {B[:9]}"], (A, B))))
        self.assertTrue(self.ok(pr(d, [GEN], (A, B), merges=(B,))))
        self.assertTrue(self.ok(pr(d, [GEN], (A, B)), "health-data-registry"))

    def test_final_does_not_fill_the_count(self):
        self.assertFalse(self.ok(pr([("src/a.py", 300)], [GEN, f"Reviewed: final {A[:9]}"])))

class Calls(unittest.TestCase):
    def t(self, cmd):
        return g.targets("Bash", {"command": cmd})

    def test_targets(self):
        self.assertEqual(self.t("gh api -X PUT repos/jtouley/covenant/pulls/39/merge -f merge_method=squash"),
                         [("jtouley/covenant", 39)])
        for glued in ("curl -sXPUT u/repos/jtouley/x/pulls/1/merge", "run(['gh','api','-X','PUT','repos/jtouley/x/pulls/1/merge'])"):
            self.assertEqual(self.t(glued), [("jtouley/x", 1)], glued)
        self.assertEqual(self.t("gh pr merge 3 -R jtouley/x --squash"), [("jtouley/x", 3)])
        self.assertEqual(self.t('gh api -X PUT repos/$R/pulls/$N/merge'), [])
        for plain in ("git merge main", "gh api repos/jtouley/x/pulls/3/merge", "grep -r auto_merge .",
                      "gh api repos/jtouley/x/pulls/3 -q .merged", "ls"):
            self.assertIsNone(self.t(plain), plain)
        self.assertEqual(g.targets("mcp__github__merge_pull_request", {"owner": "jtouley", "repo": "x", "pullNumber": 2}),
                         [("jtouley/x", 2)])

if __name__ == "__main__":
    unittest.main()
