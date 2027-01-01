#!/usr/bin/env python3
"""Sets the commit status `Reviews` on a pull request's head. Reads REPO, PR and GH_TOKEN.

A review is a PR review or comment, by the owner or a collaborator, whose first line is one of
  Reviewed: general SHA
  Reviewed: area NAME SHA
  Reviewed: final SHA
It counts posts and commits. It can't tell who really wrote a post, so it stops forgetting, not cheating.

Standard library and the `gh` CLI only. Everything on a pull request is untrusted: none of it is run, and none of it
is repeated in the status.
"""

import json
import os
import re
import subprocess

OVERRIDE = "merge-anyway"  # the label that turns the status green
TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}  # whose posts count

# One review is enough, whatever the size. A change to one of these needs two.
TWO = re.compile(
    r"^(\.github/workflows/|(.*/)?rulesets/.*\.json$|(.*/)?action\.ya?ml$|\.pre-commit-config\.yaml$|\.claude/(settings|hooks))"
    r"|(^|/)hooks/|(^|/)hooks\.json$|^reviews/reviews\.py$"
)
MARK = re.compile(r"^\s*Reviewed:\s*(general|area[ :][\w ./-]+?|final)\s+@?([0-9a-f]{7,40})\b", re.I)


def required(files):
    """(reviews needed, why)."""
    names = [n for f in files for n in (f["filename"], f.get("previous_filename")) if n]
    if any(TWO.search(n) for n in names):
        return 2, "it changes a workflow, ruleset or hook"
    return 1, "one is enough"


def marked(post):
    """(kind, sha) from the first line of a review or comment, or None."""
    if post.get("state") in ("PENDING", "DISMISSED") or post.get("author_association") not in TRUSTED:
        return None
    first = (post.get("body") or "").lstrip().split("\n")[0]
    m = MARK.match(first.replace("`", "").strip("*# \r"))
    return (" ".join(m[1].lower().replace(":", " ").split()), m[2].lower()) if m else None


def judge(files, posts, commits, fork=False):
    """(enough, why). Commits are oldest first."""
    need, why = required(files)
    shas = [c["sha"] for c in commits]
    head = shas[-1] if fork else shas[-1][:7]  # as a review line must name it
    found = []  # (kind, index of the commit read)
    for hit in filter(None, map(marked, posts)):
        at = [i for i, sha in enumerate(shas) if (sha == hit[1] if fork else sha.startswith(hit[1]))]
        if at:
            found.append((hit[0], at[-1]))
    # Every marked post is a review, two general ones included. A final review never fills the count.
    have = sum(kind != "final" for kind, _ in found)
    if have < need:
        kind = "area security" if any(k == "general" for k, _ in found) else "general"
        line = f"Reviewed: {kind} {head}"
        so_far = f" ({have} of {need}: CI/hook change)" if need > 1 else ""
        return False, f'needs a review whose first line is "{line}"{so_far}'
    after = commits[max(i for _, i in found) + 1 :]
    if any(fork or len(c.get("parents", [])) < 2 for c in after):  # own branches: merges alone need no new review
        return False, f'new commits: needs a review whose first line is "Reviewed: final {head}"'
    return True, f"{have} of {need} reviews ({why})"


def gh(*args):
    # A failure's message goes to the run's log.
    r = subprocess.run(["gh", "api", *args], stdout=subprocess.PIPE, text=True, timeout=60, check=True)
    return json.loads(r.stdout)


def pages(path):
    items = []
    for page in range(1, 41):  # asked page by page: `--paginate` can stop early without saying so
        batch = gh(f"{path}?per_page=100&page={page}")
        items += batch
        if len(batch) < 100:
            return items
    raise RuntimeError("the pull request is too large to read in full")


def check(slug, n, pr):
    """(state, description) of the status."""
    if any(label["name"] == OVERRIDE for label in pr["labels"]):
        return "success", f"reviews not checked: overridden by the {OVERRIDE} label"
    base = f"repos/{slug}"
    files = pages(f"{base}/pulls/{n}/files")
    posts = pages(f"{base}/pulls/{n}/reviews") + pages(f"{base}/issues/{n}/comments")
    commits = pages(f"{base}/pulls/{n}/commits")
    if not commits or commits[-1]["sha"] != pr["head"]["sha"]:
        raise RuntimeError("could not list every commit up to the head")  # GitHub lists 250 at most
    fork = (pr["head"]["repo"] or {}).get("full_name") != slug  # no repo: the fork is gone
    ok, why = judge(files, posts, commits, fork)
    return "success" if ok else "pending", why


def main():
    slug, n = os.environ["REPO"], os.environ["PR"]
    pr = gh(f"repos/{slug}/pulls/{n}")

    def post(state, why):
        fields = ("context=Reviews", f"state={state}", f"description={why[:140]}")
        gh(f"repos/{slug}/statuses/{pr['head']['sha']}", *(a for f in fields for a in ("-f", f)))
        print(f"{state}: {why}")

    try:
        post(*check(slug, n, pr))
    except Exception:
        post("pending", "could not check the reviews: see the Reviews run")  # never leave an old green
        raise


if __name__ == "__main__":
    main()
