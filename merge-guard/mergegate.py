#!/usr/bin/env python3
"""Says whether a pull request has the reviews its size calls for (spike).

  mergegate.py check OWNER/REPO N      exit 0 enough, 2 not enough or could not check
  mergegate.py merge OWNER/REPO N      check, then squash-merge at the checked head
  mergegate.py hook                    Claude Code PreToolUse: reads the call on stdin
  mergegate.py status OWNER/REPO N     print the commit status a workflow would POST

A review is a PR review or comment, not by a bot, whose FIRST line is
  Reviewed: general|area NAME|final SHA
It checks counts and commits. It cannot tell who wrote a post: every agent uses one account.
"""
import fnmatch, json, re, shlex, subprocess, sys

OWNERS = {"jtouley"}
DOCS = re.compile(r"^(docs/.+|runbook/.+|\.github/[^/]+|[^/]+)\.md$")       # shared-ci's rule
LOCKS = re.compile(r"(^|/)([^/]*\.lock|package-lock\.json|pnpm-lock\.yaml|\.terraform\.lock\.hcl)$")
GENERATED = {  # to move to `linguist-generated` in each repo's .gitattributes
    "health-data-registry": ["transform/models/staging/*", "transform/models/intermediate/*", "plugin/*",
                             "template/.claude/skills/*", "docs/helpers.md"],
    "wine-registry": ["dbt/models/base/*", "*_contracts.yml", "dbt/tests/contracts/*"],
}
ANY_SIZE = re.compile(r"^(\.github/workflows/|rulesets/|\.pre-commit-config\.yaml$|\.claude/(settings|hooks))"
                      r"|(^|/)(AGENTS|CLAUDE|SKILL)\.md$")                    # workflow, ruleset, hook, agents' rules
MARK = re.compile(r"^\s*Reviewed:\s*(general|area[ :][\w ./-]+?|final)\s+@?([0-9a-f]{7,40})\b", re.I)
# Repos whose own rule wins: area reviews by path, and no posted final review. Floor only: 2 for a workflow.
OWN_RULE = {"health-data-registry"}
RELEASE = re.compile(r"^(release\b|build\(deps|chore\(deps|bump\b)", re.I)


def required(repo, pr, files):
    """(reviews needed, lines counted, why)."""
    skip = GENERATED.get(repo, [])
    lines = sum(f["additions"] + f["deletions"] for f in files
                if not LOCKS.search(f["filename"]) and not any(fnmatch.fnmatch(f["filename"], p) for p in skip))
    names = [n for f in files for n in (f["filename"], f.get("previous_filename")) if n]
    docs = bool(names) and all(DOCS.match(n) for n in names)
    mech = pr["user"]["login"].startswith(("dependabot", "renovate")) or bool(RELEASE.match(pr["title"]))
    trigger = sorted(n for n in names if ANY_SIZE.search(n))
    if repo in OWN_RULE:
        flow = [n for n in trigger if n.startswith(".github/workflows/")]
        return (2, lines, f"changes {flow[0]}") if flow else (1, lines, "one review at least")
    if docs:
        return 1, lines, "docs only"
    if trigger:
        return 2, lines, f"changes {trigger[0]}"
    if mech:
        return 1, lines, "mechanical"
    return (2, lines, f"{lines} lines") if lines >= 200 else (1, lines, f"{lines} lines")


def marked(post):
    """(kind, sha) from the marker line, or None."""
    m = MARK.match((post.get("body") or "").lstrip().split("\n")[0].strip("*# "))
    return (m[1].lower(), m[2].lower()) if m else None


def judge(repo, d, find=marked, merges_ok=True):
    """(ok, reason). d: pr, files, reviews, comments, commits (oldest first)."""
    pr = d["pr"]
    need, _, why = required(repo, pr, d["files"])
    shas = [c["sha"] for c in d["commits"]]
    found = []  # (kind, index of the commit read)
    for post in d["reviews"] + d["comments"]:
        hit = None if post["user"].get("type") == "Bot" else find(post)
        if hit:
            at = [i for i, s in enumerate(shas) if s.startswith(hit[1])]
            if at:
                found.append((hit[0], at[-1]))
    # Two posts of one area are one review. A final review never fills the count.
    kinds = [k for k, _ in found if k != "final"]
    have = len(set(kinds)) if find is marked else len(kinds)
    if have < need:
        return False, f"{have} of {need} reviews ({why})"
    after = [] if repo in OWN_RULE else d["commits"][max(i for _, i in found) + 1:]
    if after and not (merges_ok and all(len(c.get("parents", [])) > 1 for c in after)):
        return False, f"{len(after)} commit(s) after the last review; no review names the head {shas[-1][:7]}"
    return True, f"{have} of {need} reviews ({why}), head covered"


NEXT = """Next step: do the missing reviews (skill: review-round; fresh reviewers, not the builder). Each posts on the PR
with this first line: `Reviewed: general <sha>` or `Reviewed: area <name> <sha>`. After a fix round, one final
review posts `Reviewed: final <head sha>`. Do not write that line for a review nobody did. If the merge cannot
wait, tell the owner and stop: the owner can merge."""


def gh(path, pages=False):
    cmd = ["gh", "api", path] + (["--paginate", "--slurp"] if pages else [])
    r = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
    if r.returncode:
        raise RuntimeError((r.stderr.strip().splitlines() or ["gh failed"])[0][:200])
    out = json.loads(r.stdout)
    return [x for page in out for x in page] if pages else out


def fetch(slug, n):
    base = f"repos/{slug}"
    d = {"pr": gh(f"{base}/pulls/{n}")}
    for key, path in (("files", "pulls/{}/files"), ("reviews", "pulls/{}/reviews"),
                      ("comments", "issues/{}/comments"), ("commits", "pulls/{}/commits")):
        d[key] = gh(f"{base}/{path.format(n)}?per_page=100", True)
    if d["commits"][-1]["sha"] != d["pr"]["head"]["sha"]:
        raise RuntimeError("could not list every commit up to the head")
    return d


def check(slug, n):
    try:
        d = fetch(slug, n)
        ok, why = judge(slug.split("/")[1], d)
        return ok, why, d["pr"]["head"]["sha"]
    except Exception as e:  # cannot check: refuse, say so
        return False, f"could not check ({type(e).__name__}: {e}). Retry; if it stays, tell the owner", None


MERGEISH = re.compile(r"pulls/[^\s/]+/merge\b|\bpr\s+merge\b|mergePullRequest|enablePullRequestAutoMerge|auto_merge"
                      r"|merge_pull_request|enable_pr_auto_merge", re.I)
TARGET = re.compile(r"repos/([\w.-]+)/([\w.-]+)/pulls/(\d+)/(?:merge|auto_merge)\b")


def targets(tool, inp):
    """None: not a merge. []: a merge we cannot read. Else [(slug, n)]."""
    if tool != "Bash":
        if not MERGEISH.search(tool):
            return None
        o, r = inp.get("owner"), inp.get("repo")
        n = inp.get("pullNumber") or inp.get("pull_number")
        return [(f"{o}/{r}", int(n))] if o and r and n else []
    cmd = inp.get("command", "")
    if not MERGEISH.search(cmd):
        return None
    # Only a command that SENDS a merge: reading /merge (GET) or grepping for it passes.
    sends = re.search(r"(-\w*X|--method|--request)[\s='\",]*(PUT|POST)|\bpr\s+merge\b|mutation|requests\.put"
                      r"|\s-f\s+merge_method|-f\s+sha=", cmd, re.I)
    if not sends:
        return None
    found = [(f"{o}/{r}", int(n)) for o, r, n in TARGET.findall(cmd)]
    for m in re.finditer(r"\bpr\s+merge\s+(\d+)[^\n;&|]*?(?:-R|--repo)[ =]([\w.-]+/[\w.-]+)", cmd):
        found.append((m[2], int(m[1])))
    return found


def hook(event):
    t = targets(event.get("tool_name", ""), event.get("tool_input") or {})
    if t is None:
        return 0
    if not t:
        print("Merge refused: cannot tell which pull request this merges. Write it literally, in one command:\n"
              "gh api -X PUT repos/OWNER/REPO/pulls/N/merge -f merge_method=squash", file=sys.stderr)
        return 2
    for slug, n in t:
        if slug.split("/")[0] not in OWNERS:
            continue
        ok, why, _ = check(slug, n)
        if not ok:
            print(f"Merge of {slug}#{n} refused: {why}.\n{NEXT}", file=sys.stderr)
            return 2
    return 0


def main(argv):
    if argv[:1] == ["hook"]:
        raw = sys.stdin.read()
        try:
            return hook(json.loads(raw))
        except Exception as e:  # a broken hook blocks merges only, never other work
            print(f"mergegate hook failed: {type(e).__name__}", file=sys.stderr)
            return 2 if MERGEISH.search(raw) else 1
    cmd, slug, n = argv[0], argv[1], int(argv[2])
    ok, why, head = check(slug, n)
    if cmd == "status":
        print(json.dumps({"sha": head, "context": "reviews", "state": "success" if ok else "failure",
                          "description": why[:140]}))
        return 0
    print(("OK: " if ok else "NOT OK: ") + why + ("" if ok else "\n" + NEXT))
    if ok and cmd == "merge":
        return subprocess.run(["gh", "api", "-X", "PUT", f"repos/{slug}/pulls/{n}/merge",
                               "-f", "merge_method=squash", "-f", f"sha={head}"]).returncode
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
