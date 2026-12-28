#!/usr/bin/env python3
"""List open pull requests from forks, and issues waiting for a reply, with the facts to rank them.

Read-only. Needs only `gh`, logged in.

    python3 open_prs.py                # table, flags, overlaps, issues
    python3 open_prs.py --json         # the same facts as JSON
    python3 open_prs.py --pr 123 124   # only these pull requests
"""

import argparse
import json
import subprocess
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

OWNER, NAME = "rhesis-ai", "rhesis"
REPO = f"{OWNER}/{NAME}"
TEAM = {"OWNER", "MEMBER", "COLLABORATOR"}
REVIEW_BOT = "peqy"
# These run without our approval, so they say nothing about the tests.
NOT_CI = ("DCO", REVIEW_BOT, "docs/readthedocs")
FAILED = {"FAILURE", "ERROR", "TIMED_OUT", "STARTUP_FAILURE"}
LARGE_DIFF = 400

PULLS = """
query($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    pullRequests(states: OPEN, first: 20, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number title url isDraft isCrossRepository createdAt additions deletions body
        mergeable reviewDecision maintainerCanModify headRefOid baseRefName
        author { login __typename }
        closingIssuesReferences(first: 5) {
          nodes { number assignees(first: 5) { nodes { login } } }
        }
        files(first: 100) { nodes { path } }
        commits(last: 50) { nodes { commit { oid committedDate } } }
        head: commits(last: 1) { nodes { commit { statusCheckRollup { contexts(first: 100) { nodes {
          ... on CheckRun { name status conclusion }
          ... on StatusContext { context state }
        } } } } } }
        comments(last: 30) { nodes { author { login } authorAssociation createdAt } }
        reviews(last: 60) {
          nodes { author { login } authorAssociation state submittedAt commit { oid } }
        }
        reviewThreads(first: 100) {
          nodes { isResolved comments(first: 1) { nodes { author { login } } } }
        }
      }
    }
  }
}
"""

ISSUES = """
query($owner: String!, $name: String!, $after: String) {
  repository(owner: $owner, name: $name) {
    issues(states: OPEN, first: 50, after: $after) {
      pageInfo { hasNextPage endCursor }
      nodes {
        number title createdAt authorAssociation
        author { login __typename }
        assignees(first: 5) { nodes { login } }
        comments(last: 1) { nodes { author { login __typename } authorAssociation createdAt } }
      }
    }
  }
}
"""


def gh(*args):
    result = subprocess.run(["gh", *args], capture_output=True, text=True)
    if result.returncode:
        raise SystemExit(f"gh {' '.join(args[:2])} failed: {result.stderr.strip()}")
    return json.loads(result.stdout)


def pages(query, field):
    after = None
    while True:
        args = ["api", "graphql", "-f", f"query={query}", "-f", f"owner={OWNER}"]
        args += ["-f", f"name={NAME}"]
        if after:
            args += ["-f", f"after={after}"]
        page = gh(*args)["data"]["repository"][field]
        yield from page["nodes"]
        if not page["pageInfo"]["hasNextPage"]:
            return
        after = page["pageInfo"]["endCursor"]


def login(node):
    return ((node.get("author") or {}).get("login") or "ghost").removesuffix("[bot]")


def days_since(stamp):
    then = datetime.fromisoformat(stamp.replace("Z", "+00:00"))
    return (datetime.now(timezone.utc) - then).days


def ci_state(pr):
    """What the tests say, leaving out the checks that run without our approval."""
    rollup = pr["head"]["nodes"][0]["commit"]["statusCheckRollup"] or {"contexts": {"nodes": []}}
    checks = {}
    for node in rollup["contexts"]["nodes"]:
        name = node.get("name") or node.get("context")
        checks[name] = node.get("conclusion") or node.get("state") or node.get("status")
    tests = {k: v for k, v in checks.items() if not k.startswith(NOT_CI)}
    failing = sorted(k for k, v in tests.items() if v in FAILED)
    runs = gh(
        "api",
        f"repos/{REPO}/actions/runs?status=action_required&head_sha={pr['headRefOid']}&per_page=50",
    )["workflow_runs"]
    if failing:
        state = "failing: " + ", ".join(failing)
    elif runs:
        state = f"needs approval ({len(runs)} runs)"
    elif not tests:
        state = "not run"
    elif any(v in {"IN_PROGRESS", "QUEUED", "PENDING", "WAITING"} for v in tests.values()):
        state = "running"
    elif "CANCELLED" in tests.values():
        state = "cancelled"
    else:
        state = "green"
    return state, checks.get("DCO") == "SUCCESS", [r["id"] for r in runs]


def bot_state(pr):
    reviews = [r for r in pr["reviews"]["nodes"] if login(r) == REVIEW_BOT]
    unresolved = sum(
        1
        for t in pr["reviewThreads"]["nodes"]
        if not t["isResolved"]
        and t["comments"]["nodes"]
        and login(t["comments"]["nodes"][0]) == REVIEW_BOT
    )
    if not reviews:
        state = "no review"
    else:
        on_head = [r for r in reviews if (r["commit"] or {}).get("oid") == pr["headRefOid"]]
        verdicts = [r["state"] for r in on_head if r["state"] != "COMMENTED"]
        state = (verdicts[-1] if verdicts else "COMMENTED").lower().replace("_", " ")
        if not on_head:
            state = "older commit"
    return state + (f", {unresolved} open" if unresolved else "")


def whose_turn(pr):
    author = login(pr)
    ours, theirs = [], [c["commit"]["committedDate"] for c in pr["commits"]["nodes"]]
    theirs.append(pr["createdAt"])
    for node in pr["comments"]["nodes"] + pr["reviews"]["nodes"]:
        stamp = node.get("createdAt") or node.get("submittedAt")
        if not stamp:  # our own review that hasn't been submitted
            continue
        if login(node) == author:
            theirs.append(stamp)
        elif node["authorAssociation"] in TEAM and login(node) != REVIEW_BOT:
            ours.append(stamp)
    if not ours:
        return "us (no reply yet)", days_since(pr["createdAt"])
    if max(theirs) > max(ours):
        return "us", days_since(max(theirs))
    return "them", days_since(max(ours))


def flags(pr, paths, merged):
    """Facts that change how a pull request is reviewed. Not verdicts."""
    found = []

    def touches(*needles):
        return any(n in p for p in paths for n in needles)

    if merged == 0:
        found.append("first contribution")
    if touches(".github/", "conftest.py", ".pre-commit", "Dockerfile", "scripts/", "Makefile"):
        found.append("READ BEFORE RUNNING: CI, build or test setup")
    if touches("pyproject.toml", "uv.lock", "package.json", "package-lock.json"):
        found.append("dependencies")
    if touches("alembic/versions/"):
        found.append("migration")
    if any(p.startswith("ee/") for p in paths):
        found.append("enterprise code")
    if touches("charts/", "docker-compose", ".env.example", "terraform/", "kubernetes/"):
        found.append("deployment config")
    if any("CHANGELOG" in p and not p.startswith("penelope/") for p in paths) or touches(
        "docs/content/changelog.mdx"
    ):
        found.append("edits a changelog")
    ui = [p for p in paths if p.endswith((".tsx", ".css")) and "__tests__" not in p]
    pictures = ("user-attachments", "![", "<img", "<video")
    if ui and not any(p in (pr["body"] or "") for p in pictures):
        found.append("UI files, no pictures")
    code = [p for p in paths if p.endswith((".py", ".ts", ".tsx")) and "test" not in p.lower()]
    if code and not any("test" in p.lower() for p in paths):
        found.append("no tests")
    if pr["additions"] + pr["deletions"] > LARGE_DIFF:
        found.append("large")
    issues = pr["closingIssuesReferences"]["nodes"]
    if not issues:
        found.append("no closing issue")
    for issue in issues:
        assigned = [a["login"] for a in issue["assignees"]["nodes"]]
        if assigned and login(pr) not in assigned:
            found.append(f"#{issue['number']} is assigned to {', '.join(assigned)}")
    if pr["baseRefName"] != "main":
        found.append(f"targets {pr['baseRefName']}")
    if not pr["maintainerCanModify"]:
        found.append("we can't push to the branch")
    return found


def describe(pr, merged_by):
    paths = [f["path"] for f in pr["files"]["nodes"]]
    merged = merged_by[login(pr)]
    ci, signed, runs = ci_state(pr)
    turn, waiting = whose_turn(pr)
    return {
        "number": pr["number"],
        "title": pr["title"],
        "url": pr["url"],
        "author": login(pr),
        "merged_before": merged,
        "draft": pr["isDraft"],
        "head": pr["headRefOid"],
        "size": f"+{pr['additions']}/-{pr['deletions']}",
        "turn": turn,
        "waiting_days": waiting,
        "ci": ci,
        "runs_to_approve": runs,
        "signed_off": signed,
        "bot": bot_state(pr),
        "mergeable": pr["mergeable"],
        "issues": [i["number"] for i in pr["closingIssuesReferences"]["nodes"]],
        "flags": flags(pr, paths, merged),
        "paths": paths,
        "commits": [c["commit"]["oid"] for c in pr["commits"]["nodes"]],
    }


def overlaps(rows):
    """Pairs that share commits (one builds on the other) or files (the second one rebases)."""
    found = []
    for i, a in enumerate(rows):
        for b in rows[i + 1 :]:
            commits = set(a["commits"]) & set(b["commits"])
            files = set(a["paths"]) & set(b["paths"])
            if commits:
                base, top = sorted((a, b), key=lambda r: len(r["commits"]))
                found.append(f"#{top['number']} builds on #{base['number']}")
            elif files:
                names = ", ".join(sorted(files)[:3]) + (" ..." if len(files) > 3 else "")
                found.append(f"#{a['number']} and #{b['number']} both change {names}")
    return found


def waiting_issues():
    """Open issues where someone outside the team wrote last."""
    found = []
    for issue in pages(ISSUES, "issues"):
        last = issue["comments"]["nodes"]
        node = last[0] if last else issue
        bot = (node.get("author") or {}).get("__typename") == "Bot"
        if bot or node["authorAssociation"] in TEAM:
            continue
        found.append(
            {
                "number": issue["number"],
                "title": issue["title"],
                "from": login(node),
                "days": days_since(node["createdAt"]),
                "kind": "comment" if last else "new issue",
                "assignees": [a["login"] for a in issue["assignees"]["nodes"]],
            }
        )
    # Newest first, so that issues left open for months don't bury the ones that need a quick reply.
    return sorted(found, key=lambda i: i["days"])


def show(rows, pairs, issues):
    print(f"{len(rows)} open pull requests from forks\n")
    print("| PR | Author (merged) | Size | Turn | Days | CI | Sign-off | peqy | Title |")
    print("|---|---|---|---|---|---|---|---|---|")
    for r in rows:
        merge = {"CONFLICTING": ", CONFLICTS", "UNKNOWN": ", conflicts unknown"}
        ci = r["ci"] + merge.get(r["mergeable"], "")
        print(
            f"| #{r['number']}{' (draft)' if r['draft'] else ''} "
            f"| {r['author']} ({r['merged_before']}) | {r['size']} | {r['turn']} "
            f"| {r['waiting_days']} | {ci} | {'ok' if r['signed_off'] else 'MISSING'} "
            f"| {r['bot']} | {r['title']} |"
        )
    print("\nFlags")
    for r in rows:
        print(f"- #{r['number']}: {'; '.join(r['flags']) or 'none'}")
    print("\nOverlaps")
    print("\n".join(f"- {p}" for p in pairs) or "- none")
    if issues is not None:
        print("\nIssues where someone outside the team wrote last")
        for i in issues:
            taken = f", assigned to {', '.join(i['assignees'])}" if i["assignees"] else ""
            print(f"- #{i['number']} ({i['kind']}, {i['from']}, {i['days']}d{taken}): {i['title']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--pr", type=int, nargs="+", help="only these pull requests")
    args = parser.parse_args()

    merged = gh("pr", "list", "-R", REPO, "-s", "merged", "-L", "5000", "--json", "author")
    merged_by = Counter(p["author"]["login"] for p in merged)
    pulls = [
        p
        for p in pages(PULLS, "pullRequests")
        if p["isCrossRepository"] and (p["author"] or {}).get("__typename") != "Bot"
    ]
    if args.pr:
        pulls = [p for p in pulls if p["number"] in args.pr]
    with ThreadPoolExecutor(8) as pool:
        rows = list(pool.map(lambda p: describe(p, merged_by), pulls))
    rows.sort(key=lambda r: (r["turn"] == "them", -r["waiting_days"], r["number"]))
    pairs = overlaps(rows)
    issues = None if args.pr else waiting_issues()

    if args.json:
        print(json.dumps({"pulls": rows, "overlaps": pairs, "issues": issues}, indent=2))
    else:
        show(rows, pairs, issues)


if __name__ == "__main__":
    main()
