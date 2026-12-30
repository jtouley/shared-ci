#!/usr/bin/env python3
"""Refuses a pull request merge until the pull request has the reviews its size calls for.

  mergegate.py check OWNER/REPO N   exit 0: enough reviews. Exit 2: not enough, or it could not check
  mergegate.py hook                 Claude Code PreToolUse hook: reads the tool call on stdin, exit 2 refuses it

A review is a PR review or comment, by the owner or a collaborator, whose first line is one of
  Reviewed: general SHA
  Reviewed: area NAME SHA
  Reviewed: final SHA
It counts posts and commits. It can't tell who really wrote a post, so it stops forgetting, not cheating.

Standard library and the `gh` CLI only, and it only reads from GitHub. Everything on a pull request is untrusted:
none of it is run, and none of it is repeated in the output.
"""

import fnmatch
import json
import os
import re
import subprocess
import sys

OWNERS = {"jtouley"}  # merges of anyone else's repos pass
TRUSTED = {"OWNER", "MEMBER", "COLLABORATOR"}  # whose posts count

# Which pull requests need how many reviews.
DOCS = re.compile(r"^(docs/.+|runbook/.+|\.github/[^/]+|[^/]+)\.md$")  # the same rule as docs-only
LOCKS = re.compile(r"(^|/)([^/]*\.lock|package-lock\.json|pnpm-lock\.yaml|\.terraform\.lock\.hcl)$")
GENERATED = {  # generated files, left out of the line count
    "wine-registry": ["dbt/models/base/*", "*_contracts.yml", "dbt/tests/contracts/*"],
}
ANY_SIZE = re.compile(  # workflows, rulesets, hooks and agents' instructions: two reviews at any size
    r"^(\.github/workflows/|rulesets/|\.pre-commit-config\.yaml$|\.claude/(settings|hooks))"
    r"|(^|/)(AGENTS|CLAUDE|SKILL)\.md$"
    r"|(^|/)hooks/|^merge-guard/mergegate\.py$"
)
# Its own rule: no final review is posted, and only a workflow change needs a second review.
OWN_RULE = {"health-data-registry"}
RELEASE = re.compile(r"^release:?\s+v?\d+(\.\d+)+([-+][\w.]+)?\s*$", re.I)  # "Release v1.2.0", nothing looser
MARK = re.compile(r"^\s*Reviewed:\s*(general|area[ :][\w ./-]+?|final)\s+@?([0-9a-f]{7,40})\b", re.I)

NEXT = """What to do next:
1. Get the missing reviews from fresh reviewers, not from whoever built the change. Each posts on the pull request
   with this as its first line: `Reviewed: general <sha>` or `Reviewed: area <name> <sha>`, naming the commit read.
2. After fixes, one final review of the latest commit posts `Reviewed: final <head sha>`.
3. A review that was already posted without the line may have it added at its top, by editing that post, naming the
   commit it really read. Never write the line for a review nobody did.
4. If the merge can't wait, tell the owner and stop: the owner can merge.
The review rules you work under can ask for more reviews than this script checks."""


# --- Does the pull request have its reviews? ---


def required(repo, pr, files):
    """(reviews needed, why)."""
    skip = GENERATED.get(repo, [])
    lines = sum(
        f["additions"] + f["deletions"]
        for f in files
        if not LOCKS.search(f["filename"]) and not any(fnmatch.fnmatch(f["filename"], p) for p in skip)
    )
    names = [n for f in files for n in (f["filename"], f.get("previous_filename")) if n]
    if repo in OWN_RULE:
        if any(n.startswith(".github/workflows/") for n in names):
            return 2, "it changes a workflow"
        return 1, "one review at least"
    if any(ANY_SIZE.search(n) for n in names):
        return 2, "it changes a workflow, a hook or agent instructions"
    if names and all(DOCS.match(n) for n in names):
        return 1, "docs only"
    author = (pr.get("user") or {}).get("login", "")
    if author.startswith(("dependabot", "renovate")) or RELEASE.match(pr["title"]):
        return 1, "a release or dependency bump"
    return (2 if lines >= 200 else 1), f"{lines} lines"


def marked(post):
    """(kind, sha) from the first line of a review or comment, or None."""
    if post.get("state") == "PENDING" or post.get("author_association") not in TRUSTED:
        return None
    first = (post.get("body") or "").lstrip().split("\n")[0]
    m = MARK.match(first.replace("`", "").strip("*# \r"))
    return (" ".join(m[1].lower().replace(":", " ").split()), m[2].lower()) if m else None


def judge(repo, pr, files, posts, commits):
    """(enough, why). Commits are oldest first."""
    need, why = required(repo, pr, files)
    shas = [c["sha"] for c in commits]
    found = []  # (kind, index of the commit read)
    for hit in filter(None, map(marked, posts)):
        at = [i for i, sha in enumerate(shas) if sha.startswith(hit[1])]
        if at:
            found.append((hit[0], at[-1]))
    # Every marked post is a review, two general ones included. A final review never fills the count.
    have = sum(kind != "final" for kind, _ in found)
    if have < need:
        return False, f"{have} of {need} reviews ({why})"
    after = [] if repo in OWN_RULE else commits[max(i for _, i in found) + 1 :]
    if any(len(c.get("parents", [])) < 2 for c in after):  # merge commits alone need no new review
        return False, f"{len(after)} commit(s) after the last review, and no review names the head {shas[-1][:7]}"
    return True, f"{have} of {need} reviews ({why}), head covered"


class CannotCheck(Exception):
    """A reason that is safe to show: it holds nothing from the pull request."""


def gh(path):
    try:
        r = subprocess.run(["gh", "api", path], capture_output=True, text=True, timeout=20)
    except FileNotFoundError:
        raise CannotCheck("the `gh` command is not installed") from None
    if r.returncode:
        status = re.search(r"HTTP \d{3}", r.stderr)
        raise CannotCheck(f"`gh api` failed ({status[0] if status else 'no answer from GitHub'})")
    return json.loads(r.stdout)


def pages(path):
    items = []
    for page in range(1, 41):  # asked page by page: `--paginate` can stop early without saying so
        batch = gh(f"{path}?per_page=100&page={page}")
        items += batch
        if len(batch) < 100:
            return items
    raise CannotCheck("the pull request is too large to read in full")


def check(slug, n):
    """(enough, why, could it check)."""
    try:
        base = f"repos/{slug}"
        pr = gh(f"{base}/pulls/{n}")
        files = pages(f"{base}/pulls/{n}/files")
        posts = pages(f"{base}/pulls/{n}/reviews") + pages(f"{base}/issues/{n}/comments")
        commits = pages(f"{base}/pulls/{n}/commits")
        if not commits or commits[-1]["sha"] != pr["head"]["sha"]:
            raise CannotCheck("could not list every commit up to the head")
        ok, why = judge(slug.split("/")[1], pr, files, posts, commits)
        return ok, why, True
    except CannotCheck as e:
        return False, str(e), False
    except Exception as e:  # an answer we don't understand: the type only, never its content
        return False, type(e).__name__, False


# --- Does a tool call send a merge? ---
# A merge is (owner, repo, number), with None for a part that can't be read. Only commands that send one count:
# text that is quoted, in a heredoc or searched for is left alone. A merge hidden well enough is missed, on purpose.

MCP_MERGE = re.compile(r"^mcp__.+__(merge_pull_request|enable_pr_auto_merge|enable_pull_request_auto_merge)$")
TOKEN = re.compile(
    r"""(?P<join>\\\n)
    | (?P<newline>\n)
    | (?P<comment>(?<![^\s;&|()])\#[^\n]*)
    | (?<!<)<<(?!<)-?[ \t]*\\?(?P<quote>['"]?)(?P<here>[A-Za-z_][\w.-]*)(?P=quote)
    | (?P<redirect>\d*>&\d*|&>)
    | (?P<end>[;&|()]+)
    | (?P<space>[ \t\r]+)
    | '(?P<single>[^']*)'?
    | "(?P<double>(?:\\.|[^"\\])*)"?
    | \\(?P<escaped>.)
    | (?P<text>[^\s;&|()<'"\\\#>]+|.)""",
    re.X | re.S,
)
COMMIT_HEREDOC = re.compile(r"""\$\(cat <<-?[ \t]*['"]?(\w+)['"]?\n.*?\n[ \t]*\1[ \t]*\n[ \t]*\)""", re.S)
BEFORE_PROGRAM = set(
    "do then else elif if while until ! { time nohup sudo env command exec timeout xargs nice stdbuf".split()
)
READ_PROGRAM = re.compile(r"gh|curl|(ba|z|da)?sh|python[\d.]*|node")
# Any address that ends like a merge. The owner and repo are read only when `repos/OWNER/REPO` is written out.
ENDPOINT = re.compile(r"(\S*)/pulls/([^/\s?]+)/(?:ccr/)?(?:auto_)?merge/?(?:\?\S*)?$")
REPO_PATH = re.compile(r"(?:https?://[^/]+/(?:api/v3/)?|/)?repos/(.+)")
GRAPHQL_MERGE = re.compile(r"\b(mergePullRequest|enablePullRequestAutoMerge)\s*\(")
CODE_CALLS = re.compile(r"subprocess|os\.system|\brun\(|check_(call|output)|requests\.|urlopen|httpx\.|Sync\(|fetch\(")
CODE_SENDS = re.compile(r"\b(PUT|POST)\b|(requests|httpx)\.(put|post)|merge_method")
CODE_TARGET = re.compile(r"repos/([\w.-]+)/([\w.-]+)/pulls/(\d+)/(?:ccr/)?(?:auto_)?merge\b")


def substitutions(text):
    """What is inside each `$(...)` of a double-quoted string, found by matching brackets."""
    done = 0
    for m in re.finditer(r"(?<!\\)\$\(", text):
        if m.start() < done:
            continue
        depth, done = 1, m.end()
        while done < len(text) and depth:
            depth += {"(": 1, ")": -1}.get(text[done], 0)
            done += 1
        yield text[m.end() : done - (not depth)]


def commands(text):
    """The simple commands a shell would run, as (words, heredoc bodies). Close enough, not a shell."""
    text = COMMIT_HEREDOC.sub("TEXT", text)  # the usual way to pass a long message: none of it runs
    found, words, bodies, waiting, word, pos = [], [], [], [], None, 0
    while pos < len(text):
        m = TOKEN.match(text, pos)
        pos, kind = m.end(), m.lastgroup
        if kind in ("single", "double", "escaped", "text"):
            value = re.sub(r'\\(["\\$`])', r"\1", m[kind]) if kind == "double" else m[kind]
            word = (word or "") + value
            if kind == "double":  # `"$(...)"` runs, quoted or not
                for inner in substitutions(m[kind]):
                    found += commands(inner)
            continue
        if kind == "join":
            continue
        if word is not None:
            words.append(word)
            word = None
        if kind == "here":
            waiting.append((m["here"], bodies))
        elif kind in ("newline", "end"):
            if words:
                found.append((words, bodies))
            words, bodies = [], []
        if kind == "newline":
            for delimiter, owner in waiting:
                close = re.compile(rf"^[ \t]*{re.escape(delimiter)}[ \t]*$", re.M).search(text, pos)
                if close:  # no closing line: it was a shift such as `$((1<<n))`, so nothing is skipped
                    owner.append(text[pos : close.start()])
                    pos = close.end() + 1
            waiting = []
    if word is not None:
        words.append(word)
    if words:
        found.append((words, bodies))
    return found


def name_or_none(part):
    return part if part and part not in (".", "..") and re.fullmatch(r"[\w.-]+", part) else None


def number_or_none(part):
    return int(part) if part and re.fullmatch(r"\d+", part) else None


def owner_and_name(parts):
    return (name_or_none(parts[0]), name_or_none(parts[1])) if len(parts) == 2 else (None, None)


def gh_pr_merge(args, repo):
    """`gh pr merge`: the merge it sends, or nothing."""
    takes_value = {"-b", "--body", "-t", "--subject", "-F", "--body-file", "-A", "--author-email"}
    takes_value.add("--match-head-commit")
    plain, rest = [], iter(args)
    for a in rest:
        if a in ("-R", "--repo"):
            repo = next(rest, "")
        elif a.startswith(("--repo=", "-R")):
            repo = a[7:] if a.startswith("--") else a[2:].lstrip("=")
        elif a in takes_value:
            next(rest, None)
        elif a in ("-h", "--help", "--disable-auto"):
            return []
        elif not a.startswith("-"):
            plain.append(a)
    if plain[:2] != ["pr", "merge"]:
        return []
    selector = plain[2] if len(plain) > 2 else ""
    url = re.match(r"https://github\.com/([\w.-]+)/([\w.-]+)/pull/(\d+)", selector)
    if url:
        return [(url[1], url[2], int(url[3]))]
    owner, name = owner_and_name(repo.split("/")[-2:] if repo else [])
    return [(owner, name, number_or_none(selector))]


def request(args, program):
    """A `gh api` or `curl` call: the merges it sends, or nothing."""
    method_flag = r"--method(?:=(.*))?|-[a-zA-Z]*X(.*)"
    field_flag = r"(-[fF]|--field|--raw-field|--input)(.*)"
    if program == "curl":
        method_flag = r"--request(?:=(.*))?|-[a-zA-Z]*X(.*)"
        field_flag = r"(-d|-T|-F|--data[\w-]*|--json|--form|--upload-file)(.*)"
    method, has_fields, plain, rest = None, False, [], iter(args)
    for a in rest:
        flag = re.fullmatch(method_flag, a)
        field = re.fullmatch(field_flag, a, re.S)
        if flag:
            method = flag[1] or flag[2] or next(rest, "")
        elif field:
            has_fields = True
            if not field[2]:
                next(rest, None)
        elif not a.startswith("-"):
            plain.append(a)
    if any(a.endswith("graphql") for a in plain) and any(GRAPHQL_MERGE.search(a) for a in args):
        return [(None, None, None)]
    if (method or ("POST" if has_fields else "GET")).lstrip("=").upper() not in ("PUT", "POST"):
        return []
    merges = []
    for m in filter(None, map(ENDPOINT.match, plain)):
        path = REPO_PATH.fullmatch(m[1])
        merges.append((*owner_and_name(path[1].split("/") if path else []), number_or_none(m[2])))
    return merges


def code_merges(code):
    """Python or JavaScript passed to an interpreter: only a call with a literal address counts."""
    if not (CODE_CALLS.search(code) and CODE_SENDS.search(code)):
        return []
    return [(owner, name, int(n)) for owner, name, n in CODE_TARGET.findall(code)]


def program_index(words):
    """Where the program is, past keywords, assignments and wrappers such as `timeout -s KILL 60`."""
    for i, word in enumerate(words):
        if word in BEFORE_PROGRAM or re.match(r"\w+=|-|\d+[smhd]?$", word):
            continue
        an_option_value = i and words[i - 1].startswith("-") and BEFORE_PROGRAM.intersection(words[:i])
        if not an_option_value or READ_PROGRAM.fullmatch(os.path.basename(word)):
            return i
    return len(words)


def shell_merges(text):
    merges = []
    for words, bodies in commands(text):
        i = program_index(words)
        if i == len(words):
            continue
        program, args = os.path.basename(words[i]), words[i + 1 :]
        is_shell = re.fullmatch(r"(ba|z|da)?sh", program)
        if program == "gh":
            repo = next((w[8:] for w in words[:i] if w.startswith("GH_REPO=")), None)
            merges += gh_pr_merge(args, repo)
            if "api" in args:
                merges += request(args[args.index("api") + 1 :], "gh")
        elif program == "curl":
            merges += request(args, "curl")
        elif is_shell or re.fullmatch(r"python[\d.]*|node", program):
            flag = r"-[a-z]*c" if is_shell else r"-c|-e"
            code = [args[k + 1] for k, a in enumerate(args[:-1]) if re.fullmatch(flag, a)]
            if not code and all(a.startswith("-") for a in args):
                code = bodies  # the program reads its code from the heredoc
            for part in code:
                if not is_shell:
                    merges += code_merges(part)
                else:
                    merges += shell_merges(part)
    return merges


def targets(tool, inp):
    """The merges a tool call sends. Empty: it sends none."""
    if tool == "Bash":
        return shell_merges(inp.get("command", ""))
    if not MCP_MERGE.match(tool):
        return []
    n = inp.get("pullNumber") or inp.get("pull_number")
    return [(name_or_none(inp.get("owner")), name_or_none(inp.get("repo")), number_or_none(str(n)))]


# --- The hook and the command line ---


def refuse(text):
    print(text, file=sys.stderr)
    return 2


def hook(event):
    for owner, repo, n in targets(event.get("tool_name", ""), event.get("tool_input") or {}):
        if owner and owner.lower() not in OWNERS:
            continue
        if not (owner and repo and n):
            return refuse(
                "Merge refused: can't tell which pull request this merges. Write it out literally, for example\n"
                "gh api -X PUT repos/OWNER/REPO/pulls/N/merge -f merge_method=squash\n"
                "or gh pr merge N -R OWNER/REPO.\n"
                "If that is not possible, tell the owner: the owner can merge."
            )
        ok, why, checked = check(f"{owner}/{repo}", n)
        if ok:
            continue
        if not checked:
            return refuse(
                f"Merge of {owner}/{repo}#{n} refused: the reviews could not be checked: {why}.\n"
                "Try again. If it still fails, tell the owner: the owner can merge."
            )
        return refuse(f"Merge of {owner}/{repo}#{n} refused: {why}.\n{NEXT}")
    return 0


# For input the hook can't read at all: refuse only what looks like a merge.
LOOKS_LIKE_MERGE = re.compile(r"pulls/[^\s/\"]+/(ccr/)?(auto_)?merge|\bpr\s+merge\b|merge_pull_request|auto_merge")


def main(argv):
    if argv == ["hook"]:
        raw = ""
        try:
            raw = sys.stdin.buffer.read().decode("utf-8", "replace")
            return hook(json.loads(raw))
        except Exception as e:  # a broken hook must never block other work
            if not LOOKS_LIKE_MERGE.search(raw):
                return 0
            return refuse(
                f"Merge refused: the merge check failed ({type(e).__name__}), so the reviews were not checked.\n"
                "Tell the owner: the owner can merge."
            )
    m = re.fullmatch(r"check ([\w.-]+/[\w.-]+) (\d+)", " ".join(argv))
    if not m:
        return refuse("usage: mergegate.py check OWNER/REPO N | mergegate.py hook")
    ok, why, checked = check(m[1], int(m[2]))
    if ok:
        print(f"OK: {why}")
        return 0
    print(f"NOT OK: {why}\n{NEXT}" if checked else f"NOT OK: could not check: {why}. The owner can merge.")
    return 2


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
