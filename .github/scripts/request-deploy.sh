#!/usr/bin/env bash
# Ask rhesis-gitops to deploy an image tag, and wait for the result.
# This log is public, so it only shows the outcome and a link.
#
# Env: ENVIRONMENT, TAG (empty = from REVISION), SERVICE (values key, empty = every deploy-all service),
#      REVISION (full chart commit, empty = keep the current one),
#      PROMOTE_CONFIG (true = also move prd's config to what stg ran),
#      EVENT (only workflow_dispatch may move a tag back), GH_TOKEN
set -euo pipefail

TAG="${TAG:-${REVISION:0:8}}"
: "${ENVIRONMENT:?}" "${TAG:?}" "${EVENT:?}" "${GH_TOKEN:?}"
RUNS="repos/rhesis-ai/rhesis-gitops/actions"

RUN=$(jq -n --arg environment "$ENVIRONMENT" --arg service "${SERVICE:-all}" --arg tag "$TAG" \
  --arg chart "${REVISION:-}" --arg config "${PROMOTE_CONFIG:-false}" \
  --arg manual "$([ "$EVENT" = workflow_dispatch ] && echo true || echo false)" \
  --arg source "$GITHUB_SERVER_URL/$GITHUB_REPOSITORY/actions/runs/$GITHUB_RUN_ID" \
  '{ref: "main", return_run_details: true, inputs: $ARGS.named}' \
  | gh api -X POST "$RUNS/workflows/deploy.yml/dispatches" --input -)
ID=$(jq -er .workflow_run_id <<<"$RUN")
echo "Deploying ${SERVICE:-all services} $TAG to $ENVIRONMENT: $(jq -r .html_url <<<"$RUN")"

while true; do
  sleep "${POLL_SECONDS:-15}"
  # A failed request is no failed deploy. The job's timeout ends this.
  RESULT=$(gh api "$RUNS/runs/$ID" --jq 'select(.status == "completed") | .conclusion' 2>/dev/null) || continue
  case "$RESULT" in
    "") ;;
    success) echo "Deployed."; exit 0 ;;
    *) echo "::error::The deploy ended with: $RESULT. See the link above."; exit 1 ;;
  esac
done
