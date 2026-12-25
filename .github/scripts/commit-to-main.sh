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

# A just-opened pull request has no checks yet, and gh treats that as a failure
# rather than something to wait for, so give them a moment to register first.
for _ in $(seq 1 20); do
  [ "$(gh pr checks "$PR" --json name --jq 'length' 2>/dev/null || echo 0)" -gt 0 ] && break
  sleep 15
done

# Wait for every check, not only the one main requires.
if ! gh pr checks "$PR" --watch --interval 30; then
  echo "::error::Checks failed on #$PR, so nothing was written to main."
  exit 1
fi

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
