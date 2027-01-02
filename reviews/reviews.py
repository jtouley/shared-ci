#!/usr/bin/env python3
"""Sets the commit status `Reviews` on a pull request's head. Reads REPO, PR and GH_TOKEN.

A review is a PR review or comment, by the owner or a collaborator, whose first line is one of
  Reviewed: general SHA, must fix: N
  Reviewed: area NAME SHA, must fix: N
  Reviewed: final SHA, must fix: N
It counts posts and commits. It can't tell who really wrote a post, so it stops forgetting, not cheating.

Standard library and the `gh` CLI only. Everything on a pull request is untrusted: none of it is run, and none of it
is repeated in the status but a finding ID.
"""

import base64
import json
import os
import re
import subprocess

OVERRIDE = "merge-anyway"  # the label that turns the status green
TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}  # whose posts count

# One review is enough, unless the change is big or touches one of these.
MAX_LINES = 600  # added plus removed; lock files and what the base branch marks generated don't count
LOCK = re.compile(r"(^|/)([^/]*\.lock|package-lock\.json|npm-shrinkwrap\.json|pnpm-lock\.yaml|go\.sum|\.terraform\.lock\.hcl)$")
TWO = re.compile(
    r"^(\.github/workflows/|(.*/)?rulesets/.*\.json$|(.*/)?action\.ya?ml$|\.pre-commit-config\.yaml$|\.claude/(settings|hooks))"
    r"|(^|/)hooks/|(^|/)hooks\.json$|^reviews/reviews\.py$"
)
MARK = re.compile(
    r"Reviewed:\s*(general|area[ :][\w ./-]+?|final)\s+@?([0-9a-f]{7,40}),\s*must fix:\s*(0|[1-9][0-9]*)", re.I
)
ITEM = re.compile(r"(Resolved )?([A-Z][1-9][0-9]*):[ \t]+\S.*")
# A post that doesn't parse but has one of these was meant as a review.
HEADER = re.compile(r"reviewed(\s*:|\W+(general|area|final)\b.*?\b[0-9a-f]{7,40}\b)", re.I)
BLOCKING = re.compile(r"must[ -]fix[*_]*\s*:[*_ ]*0*[1-9]", re.I)
BAD_HEADER = "edit the review header: expected Reviewed: <kind> <sha>, must fix: <count>"


def generated(attributes):
    """A test for the paths a .gitattributes marks linguist-generated. The last matching line wins."""
    rules = []
    for line in attributes.splitlines():
        pattern, *marks = line.split() or [""]
        glob = re.escape(pattern.lstrip("/")).replace(r"\*\*/", "(.*/)?").replace(r"\*\*", ".*")
        glob = glob.replace(r"\*", "[^/]*").replace(r"\?", "[^/]")
        anywhere = "" if "/" in pattern else "(.*/)?"
        for mark in marks:
            if mark.lstrip("-!").split("=")[0] == "linguist-generated":
                rules.append((anywhere + glob, mark in ("linguist-generated", "linguist-generated=true")))
    return lambda name: next((on for rx, on in reversed(rules) if re.fullmatch(rx, name)), False)


def required(files, attributes="", cut_short=False):
    """(reviews needed, why, why in a few words)."""
    names = [n for f in files for n in (f["filename"], f.get("previous_filename")) if n]
    if any(TWO.search(n) for n in names):
        return 2, "it changes a workflow, ruleset or hook", "CI/hook change"
    if cut_short:
        return 2, "it changes more files than GitHub lists", "over 3000 files"
    exempt = generated(attributes)
    counted = [f for f in files if not (LOCK.search(f["filename"]) or exempt(f["filename"]))]
    if sum(f.get("additions", 0) + f.get("deletions", 0) for f in counted) > MAX_LINES:
        return 2, f"it changes over {MAX_LINES} lines", f"over {MAX_LINES} lines"
    return 1, "one is enough", ""


class InvalidReview(ValueError):
    """A trusted review declaration needs correction."""


def meant(text):
    """Whether a post that doesn't parse was meant as a review. Quoted text and code blocks don't count."""
    text = re.sub(r"(?ms)^ {0,3}(```|~~~).*?(^ {0,3}\1|\Z)", "", text)
    lines = [s.strip() for s in text.splitlines() if s.strip() and not s.lstrip().startswith(">")]
    for line in lines:  # the header's place: any headings, then the first line of text
        if HEADER.match(re.sub(r"[`*_]", "", line).lstrip("#-+ ")):
            return True
        if not line.startswith("#"):
            break
    return bool(BLOCKING.search(re.sub(r"`[^`\n]*`", "", "\n".join(lines))))


def marked(post):
    """Read only explicit declarations. Never interpret review prose as a verdict."""
    if post.get("state") in ("PENDING", "DISMISSED") or post.get("author_association") not in TRUSTED:
        return None
    first, _, body = (post.get("body") or "").lstrip().partition("\n")
    first = first.replace("`", "").strip("*# \r")
    m = MARK.fullmatch(first)
    if not m:
        if first.lower().startswith("reviewed:") or meant(post.get("body") or ""):
            raise InvalidReview(BAD_HEADER)
        return None
    kind = " ".join(m[1].lower().replace(":", " ").split())
    issues, resolved = set(), set()
    for line in body.splitlines():
        item = ITEM.fullmatch(re.sub(r"^[-*+] +", "", line.strip()).replace("**", ""))  # bullets and bold too
        if item:
            if item[2] in issues or item[2] in resolved:
                raise InvalidReview("use each finding ID once per review")
            (resolved if item[1] else issues).add(item[2])
    if str(len(issues)) != m[3]:
        raise InvalidReview("must-fix count needs matching lines like F1: description")
    if resolved and kind != "final":
        raise InvalidReview("only a final review can resolve findings")
    if post.get("state") == "CHANGES_REQUESTED" and not issues:
        raise InvalidReview("a changes-requested review must list its blockers")
    return kind, m[2].lower(), issues, resolved


def judge(files, posts, commits, fork=False, attributes="", cut_short=False):
    """Commits are oldest first. GitHub returns reviews and comments in separate lists."""
    need, why, short = required(files, attributes, cut_short)
    shas = [c["sha"] for c in commits]
    head = shas[-1]
    if not fork and sum(s.startswith(head[:7]) for s in shas) == 1:
        head = head[:7]
    initial = []
    blockers = set()
    raised = set()  # by first reviews; a final may name one again, as still open
    latest = ""
    finals = []
    for post in posts:
        try:
            hit = marked(post)
        except InvalidReview as exc:
            return False, str(exc)
        if not hit:
            continue
        kind, sha, issues, resolved = hit
        matches = [s for s in shas if (s == sha if fork else s.startswith(sha))]
        if len(matches) > 1 or (fork and len(sha) != 40):
            return False, "review must name an unambiguous PR commit (full SHA on forks)"
        # Replaced history loses review credit, never the findings.
        current = matches == [shas[-1]]
        if matches and kind != "final":
            initial.append((kind, current))
        if kind != "final":
            if raised & issues:
                return False, f"two reviews use {min(raised & issues)}: give each finding its own ID"
            raised.update(issues)
        blockers.update(issues)
        # A final posted before a blocker (or its edit) cannot clear it.
        when = post.get("updated_at") or post.get("submitted_at") or post.get("created_at") or ""
        if issues:
            latest = max(latest, when)
        elif kind == "final" and current:
            finals.append((resolved, when))

    have = len(initial)
    if have < need:
        area = "area security" if short == "CI/hook change" else "area tests"
        kind = area if any(k == "general" for k, _ in initial) else "general"
        line = f"Reviewed: {kind} {head}, must fix: <count>"
        so_far = f" ({have} of {need}: {short})" if need > 1 else ""
        return False, f'review needs first line "{line}"{so_far}'
    if blockers or not all(current for _, current in initial):
        if not any(ids == blockers and (not latest or when > latest) for ids, when in finals):
            detail = f" with {len(blockers)} Resolved lines" if blockers else ""
            return False, f'needs "Reviewed: final {head}, must fix: 0"{detail}'
    return True, f"{have} of {need} reviews ({why}), no open blockers"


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


def attributes_at(base, sha):
    try:
        content = gh(f"{base}/contents/.gitattributes?ref={sha}")["content"]
    except subprocess.CalledProcessError:  # no such file, or unreadable: nothing is exempt
        return ""
    return base64.b64decode(content).decode(errors="replace")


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
    attributes = attributes_at(base, pr["base"]["sha"])  # the base's, so a pull request can't exempt itself
    cut_short = len(files) < pr.get("changed_files", 0)  # GitHub lists 3000 files at most
    ok, why = judge(files, posts, commits, fork, attributes, cut_short)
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
