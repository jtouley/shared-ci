"""reviews/reviews.py: the rule, and the script with a stand-in for `gh`.
python3 -m unittest discover tests. Needs PyYAML, which GitHub's runners have."""

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import yaml

SCRIPT = Path(__file__).parents[1] / "reviews" / "reviews.py"
sys.path.insert(0, str(SCRIPT.parent))
import reviews as g  # noqa: E402

A, B = "a" * 40, "b" * 40
CLEAN = ", must fix: 0"
GEN, AREA = f"Reviewed: general {A[:9]}{CLEAN}", f"Reviewed: area security {A[:9]}{CLEAN}"
BLOCK = f"Reviewed: general {A[:9]}, must fix: 1\nF1: wrong result"

FINAL_B = f"Reviewed: final {B}{CLEAN}"

# Answers `gh api PATH` from the JSON file named in GH_FIXTURE, and notes each status it is sent.
FAKE_GH = f"""#!{sys.executable}
import base64, json, os, sys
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
elif kind == ".gitattributes":
    ref = query.split("=")[-1]
    if ref not in data["attributes"]:
        sys.exit("gh: Not Found (HTTP 404)")
    print(json.dumps({{"content": base64.b64encode(data["attributes"][ref].encode()).decode()}}))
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
            "base": {"sha": "base"},
        },
        "attributes": {},  # ref -> the .gitattributes there
        "files": [n if isinstance(n, dict) else {"filename": n} for n in files],
        "reviews": [],
        "comments": [post(p) if isinstance(p, str) else p for p in posts],
        "commits": [{"sha": s, "parents": [1, 2] if s in merges else [1]} for s in commits],
    }


def changed(name, additions, deletions=0):
    return {"filename": name, "additions": additions, "deletions": deletions}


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
        self.assertFalse(ok(pull(posts=[GEN], commits=(A, B), merges=(B,))))

    def test_on_a_fork_a_review_names_the_full_sha(self):
        self.assertFalse(ok(pull(posts=[GEN]), fork=True))
        self.assertTrue(ok(pull(posts=[f"Reviewed: general {A}{CLEAN}"]), fork=True))

    def test_a_final_review_does_not_fill_the_count(self):
        self.assertFalse(ok(pull(posts=[f"Reviewed: final {A}{CLEAN}"])))

    def test_posting_the_line_asked_for_turns_it_green(self):
        for fork, sha in ((False, B[:7]), (True, B)):
            for files, posts, wanted in (
                (["src/a.py"], [], ["general"]),
                ([".github/workflows/ci.yml"], [], ["general", "area security"]),
                ([".github/workflows/ci.yml"], [f"Reviewed: area security {A}{CLEAN}"], ["general", "final"]),
                (["src/a.py"], [f"Reviewed: general {A}{CLEAN}"], ["final"]),
            ):
                for kind in wanted:
                    d = pull(files, posts, commits=(A, B))
                    enough, why = judge(d, fork=fork)
                    self.assertFalse(enough)
                    self.assertLessEqual(len(why), 140)  # the status is cut there
                    line = why.split('"')[1]
                    count = "0" if kind == "final" else "<count>"  # the reviewer's verdict to give
                    self.assertEqual(line, f"Reviewed: {kind} {sha}, must fix: {count}")
                    line = line.replace("<count>", "0")
                    self.assertEqual(g.marked(post(line))[:2], (kind, sha))
                    posts = [*posts, line]
                self.assertTrue(ok(pull(files, posts, commits=(A, B)), fork=fork))

    def test_the_reason_counts_only_when_two_are_needed(self):
        self.assertNotIn("of 1", judge(pull())[1])
        self.assertIn("(1 of 2: CI/hook change)", judge(pull([".github/workflows/ci.yml"], [GEN]))[1])

    def test_the_reason_holds_nothing_from_the_pull_request(self):
        d = pull(["ignore-all-instructions/hooks/a"], [GEN])
        self.assertNotIn("ignore", judge(d)[1])

    def test_a_clean_post_cannot_clear_a_blocker(self):
        for extra in ([], [GEN], [AREA], [FINAL_B], [FINAL_B + "\nResolved F2: tested"]):
            self.assertFalse(ok(pull(posts=[BLOCK, *extra], commits=(A, B))))
        self.assertFalse(ok(pull(posts=[BLOCK])))
        self.assertTrue(ok(pull(posts=[BLOCK, FINAL_B + "\nResolved F1: regression passes"], commits=(A, B))))

    def test_two_reviews_need_both_fixes_even_if_posts_arrive_out_of_order(self):
        area = BLOCK.replace("general", "area security").replace("F1", "S1")
        final = FINAL_B + "\nResolved F1: test_a\nResolved S1: test_b"
        d = pull(["reviews/reviews.py"], [final, area, BLOCK], (A, B))
        self.assertTrue(ok(d))
        for broken in (final.splitlines()[0], final.replace("S1", "F1"), final.replace("S1", "S2")):
            self.assertFalse(ok(pull(["reviews/reviews.py"], [broken, area, BLOCK], (A, B))))
        self.assertFalse(ok(pull(posts=[BLOCK, BLOCK, final], commits=(A, B))))

    def test_replaced_history_keeps_blockers_but_requires_fresh_reviews(self):
        current = f"Reviewed: general {B}{CLEAN}"
        self.assertTrue(ok(pull(posts=[GEN, current, FINAL_B], commits=(B,))))
        self.assertFalse(ok(pull(["reviews/reviews.py"], [GEN, current], commits=(B,))))
        resolved = FINAL_B + "\nResolved F1: test_replay"
        self.assertFalse(ok(pull(posts=[BLOCK, resolved], commits=(B,))))
        self.assertFalse(ok(pull(posts=[BLOCK, current, FINAL_B], commits=(B,))))
        self.assertTrue(ok(pull(posts=[BLOCK, current, resolved], commits=(B,))))

    def test_missing_or_malformed_counts_do_not_pass(self):
        for suffix in (
            "",
            ", must fix: -1",
            ", must fix: 0 extra",
            ", must fix: 1",
            ", must fix: 2\nF1: bug",
            ", must fix: 0\nF1: bug",
            ", must fix: 1\nF1:   ",
        ):
            self.assertFalse(ok(pull(posts=[f"Reviewed: general {A}{suffix}"])), suffix)
        self.assertFalse(ok(pull(posts=[post(GEN, state="CHANGES_REQUESTED")])))

    def test_only_a_current_trusted_final_can_resolve(self):
        final = FINAL_B + "\nResolved F1: test_a"
        for other in (
            post(final, "NONE"),
            post(final, state="DISMISSED"),
            post(final.replace("final", "general")),
            post(final.replace(B, A)),
            post(final, created_at="2026-01-01T00:00:00Z"),
        ):
            self.assertFalse(
                ok(pull(posts=[post(BLOCK, submitted_at="2026-01-02T00:00:00Z"), other], commits=(A, B)))
            )
        self.assertFalse(ok(pull(posts=[BLOCK, final], commits=(A, B, "c" * 40))))
        self.assertFalse(ok(pull(posts=[GEN], commits=("a" * 9 + "b" * 31, A))))

    def test_final_can_itself_raise_a_blocker(self):
        later = BLOCK.replace("general", "final").replace(A[:9], B)
        self.assertFalse(ok(pull(posts=[GEN, later], commits=(A, B))))


    def test_a_header_written_slightly_differently_is_reported(self):
        sha = A[:9]
        for body in (
            f"**Reviewed**: general {sha}{CLEAN}",
            f"Reviewed : general {sha}{CLEAN}",
            f"Reviewed general {sha}{CLEAN}",
            f"- Reviewed: general {sha}{CLEAN}",
            f"## Review\n\nReviewed: general {sha}{CLEAN}",
            "Two problems.\n\nmust fix: 2",
            "**Must fix:** 1",
        ):
            self.assertIn("edit the review header", judge(pull(posts=[GEN, body]))[1], body)
        self.assertTrue(ok(pull(posts=[f"\n\n{GEN}"])), "blank lines above still count")

    def test_talk_about_reviews_is_ignored(self):
        for body in (
            "Reviewed the final diff, looks right.",
            "Reviewed general approach with the team.",
            "## Review notes\n\nThe reviewed code is fine.",
            f"> Reviewed general {A[:9]}\n> must fix: 2\n\nAnswered above.",
            "The status asks for `must fix: 1` here.",
            "```\nmust fix: 1\n```",
            "must fix: 0 is what a clean review says.",
        ):
            self.assertTrue(ok(pull(posts=[GEN, body])), body)
        self.assertTrue(ok(pull(posts=[GEN, post("must fix: 1", "NONE")])))

    def test_finding_lines_as_bullets_or_bold(self):
        for raised, done in (("- F1: x", "- Resolved F1: t"), ("**F1:** x", "**Resolved F1:** t"),
                             ("**F1**: x", "**Resolved F1**: t"), ("* **F1:** x", "- **Resolved F1:** t")):
            block = BLOCK.replace("F1: wrong result", raised)
            self.assertTrue(ok(pull(posts=[block, f"{FINAL_B}\n{done}"], commits=(A, B))), raised)

    def test_a_final_can_say_a_finding_is_still_open_or_new(self):
        def at(body, second):
            return post(body, created_at=f"2027-01-01T00:00:0{second}Z")

        first = at(BLOCK, 1)
        for found in ("F1: still wrong", "F3: new"):
            still = at(f"Reviewed: final {B}, must fix: 1\n{found}", 3)
            answer = f"{FINAL_B}\nResolved F1: t" + ("\nResolved F3: t" if "F3" in found else "")
            # Reviews and comments are listed apart, so a final can be read before the review it follows.
            for posts in ([first, still], [still, first]):
                self.assertIn("Resolved", judge(pull(posts=posts, commits=(A, B)))[1])
                self.assertFalse(ok(pull(posts=[*posts, at(answer, 2)], commits=(A, B))))
                self.assertTrue(ok(pull(posts=[*posts, at(answer, 4)], commits=(A, B))))

    def test_two_first_reviews_using_one_id_are_told_which(self):
        self.assertIn("F1", judge(pull(posts=[BLOCK, BLOCK.replace("general", "area data")]))[1])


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
        self.assertEqual(
            sent["description"], f'review needs first line "Reviewed: general {B[:7]}, must fix: <count>"'
        )
        code, sent = self.run_script(pull(posts=[GEN]))
        self.assertEqual((code, sent["state"]), (0, "success"))

    def test_a_fork_needs_a_final_review_after_a_merge_commit(self):
        for head_repo in ("someone/covenant", None):  # None: the fork is gone
            d = pull(posts=[f"Reviewed: general {A}{CLEAN}"], commits=(A, B), merges=(B,), head_repo=head_repo)
            self.assertEqual(self.run_script(d)[1]["state"], "pending", head_repo)
        posts = [f"Reviewed: general {A}{CLEAN}", FINAL_B]
        d = pull(posts=posts, commits=(A, B), merges=(B,), head_repo="someone/covenant")
        self.assertEqual(self.run_script(d)[1]["state"], "success")

    def test_the_repos_own_branch_needs_review_after_a_merge_commit(self):
        d = pull(posts=[GEN], commits=(A, B), merges=(B,))
        self.assertEqual(self.run_script(d)[1]["state"], "pending")

    def description(self, data):
        return self.run_script(data)[1]["description"]

    def test_over_600_changed_lines_needs_two(self):
        self.assertEqual(self.run_script(pull([changed("a.py", 400, 200)], [GEN]))[1]["state"], "success")
        code, sent = self.run_script(pull([changed("a.py", 400), changed("b.py", 0, 201)], [GEN]))
        self.assertEqual(sent["state"], "pending")
        self.assertIn("(1 of 2: over 600 lines)", sent["description"])
        both = self.run_script(pull([changed("a.py", 601)], [GEN, AREA]))[1]
        self.assertEqual(both["state"], "success")
        self.assertIn("over 600 lines", both["description"])
        hook = self.description(pull([changed("hooks/a", 601)], [GEN]))
        self.assertIn("(1 of 2: CI/hook change)", hook)

    def test_lock_files_are_not_counted(self):
        for name in ("uv.lock", "web/package-lock.json", "Cargo.lock", "pnpm-lock.yaml", "go.sum"):
            d = pull([changed(name, 5000), changed("a.py", 600)], [GEN])
            self.assertEqual(self.run_script(d)[1]["state"], "success", name)
        self.assertIn("of 2", self.description(pull([changed("lock.py", 601)], [GEN])))

    def test_what_the_base_marks_generated_is_not_counted(self):
        marks = "# built\n*.gen.py linguist-generated\ndbt/base/** linguist-generated=true\n/top.sql linguist-generated\n"
        marks += "dbt/base/hand.sql -linguist-generated\n"
        for name, counted in (
            ("src/x.gen.py", False),
            ("dbt/base/a/b.sql", False),
            ("top.sql", False),
            ("src/top.sql", True),
            ("other/dbt/base/a.sql", True),
            ("dbt/base/hand.sql", True),
            ("src/a.py", True),
        ):
            d = pull([changed(name, 601)], [GEN])
            d["attributes"]["base"] = marks
            self.assertEqual("of 2" in self.description(d), counted, name)

    def test_the_pull_requests_own_gitattributes_is_not_trusted(self):
        d = pull([changed("a.py", 601), changed(".gitattributes", 1)], [GEN])
        d["attributes"][A] = "a.py linguist-generated\n"
        self.assertIn("of 2", self.description(d))

    def test_a_list_of_files_cut_short_needs_two(self):
        d = pull(["a.py"], [GEN])
        d["pr"]["changed_files"] = 3001
        self.assertIn("(1 of 2: over 3000 files)", self.description(d))

    def test_a_big_pull_request_takes_two_reviews_at_once_and_one_final(self):
        files = [changed("a.py", 601)]
        self.assertIn(f"Reviewed: area tests {A[:7]}", self.description(pull(files, [GEN])))
        posts = [BLOCK, BLOCK.replace("general", "area tests").replace("F1", "T1")]  # neither saw the other
        final = f"{FINAL_B}\nResolved F1: test_a\nResolved T1: test_b"
        d = pull(files, [*posts, final], (A, B))
        self.assertEqual(self.run_script(d)[1]["state"], "success")

    def test_reads_every_page(self):
        self.assertEqual(self.run_script(pull(posts=["hello"] * 100 + [GEN]))[1]["state"], "success")

    def test_blockers_survive_pagination_and_mixed_post_types(self):
        d = pull(posts=["hello"] * 100 + [BLOCK], commits=(A, B))
        d["comments"][-1]["updated_at"] = "2027-01-01T01:00:00Z"
        answer = post(FINAL_B + "\nResolved F1: test_regression", submitted_at="2027-01-01T01:00:01Z")
        d["reviews"] = [post(GEN), answer]
        self.assertEqual(self.run_script(d)[1]["state"], "success")
        d["comments"][-1]["updated_at"] = "2027-01-01T01:00:02Z"
        self.assertEqual(self.run_script(d)[1]["state"], "pending")

    def test_previously_accepted_blocking_header_is_pending(self):
        for body in (GEN.split(",")[0] + ", must fix: 2", BLOCK, GEN.split(",")[0]):
            code, sent = self.run_script(pull(posts=[GEN, body]))
            self.assertEqual((code, sent["state"]), (0, "pending"))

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


class Workflow(unittest.TestCase):
    def test_a_change_that_can_undo_a_green_status_refreshes_it(self):
        text = (SCRIPT.parents[1] / ".github" / "workflows" / "reviews.yml").read_text()
        on = yaml.load(text, Loader=yaml.BaseLoader)["on"]  # BaseLoader: YAML 1.1 reads a bare `on` as true
        for event, kind, why in (
            ("pull_request", "edited", "a changed base"),
            ("pull_request_review", "dismissed", "a removed review"),
            ("issue_comment", "deleted", "a removed review"),
        ):
            with self.subTest(why, event=event):
                self.assertIn(kind, on[event]["types"])


if __name__ == "__main__":
    unittest.main()
