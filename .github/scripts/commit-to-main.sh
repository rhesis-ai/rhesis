#!/usr/bin/env bash
# Put already-staged changes on main through a pull request, and print the SHA they
# landed as.
#
# main requires the DCO check, and DCO only ever runs on a pull request, so a commit
# pushed straight to main carries no DCO status and the push is refused. Everything
# that writes to main from CI comes through here. The commit is signed off, so DCO
# passes on its own and none of this needs a ruleset bypass.
#
# Usage: commit-to-main.sh <branch> <subject> [body]
# Needs GH_TOKEN, a checkout with push credentials, and git user.name/user.email set.
set -euo pipefail

BRANCH="$1"
SUBJECT="$2"
BODY="${3:-}"

# Everything below logs to stderr; fd 3 carries the one line callers read.
exec 3>&1 1>&2

# From any other branch, the pull request would bring that branch's commits along.
if [ "$(git branch --show-current)" != main ]; then
  echo "::error::commit-to-main.sh starts from main, not $(git branch --show-current)."
  exit 1
fi
git checkout -b "$BRANCH"
if [ -n "$BODY" ]; then
  git commit -s -m "$SUBJECT" -m "$BODY"
else
  git commit -s -m "$SUBJECT"
fi
# The branch is named by its caller for this run, so a re-run reuses its own branch
# and overwrites only what an earlier attempt of the same run left behind.
git push --force origin "$BRANCH"

find_pr() {
  gh pr list --head "$BRANCH" --base main --state open --json number --jq '.[0].number // empty'
}
PR=$(find_pr)
if [ -z "$PR" ]; then
  gh pr create --base main --head "$BRANCH" --title "$SUBJECT" \
    --body "${BODY:-Opened by a release workflow.}"
  PR=$(find_pr)
fi
if [ -z "$PR" ]; then
  echo "::error::Couldn't open or find a pull request for $BRANCH."
  exit 1
fi

# main requires DCO and lint. DCO is done in a second and lint registers only after the
# jobs it sums up, so "nothing is pending" can be true before lint exists: wait until
# both have passed and nothing else is running. The review bot is left out; it isn't
# required, and a release shouldn't stop because it is down.
checks() {
  gh pr checks "$PR" --json name,bucket \
    --jq ".[] | select(.name != \"peqy\") | select($1) | .name" 2>/dev/null || true
}
for attempt in $(seq 1 120); do
  FAILED=$(checks '.bucket == "fail" or .bucket == "cancel"')
  if [ -n "$FAILED" ]; then
    echo "::error::Checks failed on #$PR, so nothing was written to main: ${FAILED//$'\n'/, }"
    exit 1
  fi
  PASSED=$(checks '(.name == "DCO" or .name == "lint") and .bucket == "pass"' | sort -u | wc -l)
  if [ "$PASSED" -eq 2 ] && [ -z "$(checks '.bucket == "pending"')" ]; then
    break
  fi
  if [ "$attempt" -eq 120 ]; then
    echo "::error::DCO and lint didn't pass on #$PR in time, so nothing was written to main."
    exit 1
  fi
  sleep 15
done

# Squash is the only merge method main allows, and GitHub rebuilds the message from
# the branch, which drops the trailer, so pass the sign-off back in explicitly.
if ! gh pr merge "$PR" --squash --subject "$SUBJECT (#$PR)" \
     --body "$(git log -1 --format=%b HEAD)"; then
  echo "::error::Couldn't merge #$PR — main may have changed the same files since."
  exit 1
fi

# GitHub can take a moment to report the squash commit.
for _ in $(seq 1 10); do
  SHA=$(gh pr view "$PR" --json mergeCommit --jq '.mergeCommit.oid // empty')
  if [ -n "$SHA" ]; then
    echo "$SHA" >&3
    exit 0
  fi
  sleep 3
done
echo "::error::#$PR merged but never reported a merge commit."
exit 1
