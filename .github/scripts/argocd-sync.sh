#!/usr/bin/env bash
# Sync an ArgoCD Application and wait for it to be healthy. With SERVICE set,
# only that service's Deployment is synced and waited on. A backend deploy syncs
# the whole app: ArgoCD skips hooks in a partial sync, and with them the migrations.
#
# Env: APP, SERVICE (values key, empty = whole app), ARGOCD_SERVER, ARGOCD_AUTH_TOKEN
# Uses the kubeconfig argocd-set-image-tags.sh wrote, to recover from a lost migration Job.
set -euo pipefail

: "${APP:?}" "${ARGOCD_SERVER:?}" "${ARGOCD_AUTH_TOKEN:?}"

# Values key (camelCase) → Deployment name. workers[0] is worker-default, the
# only worker type today; add more here if workers[1..] ever appear.
case "${SERVICE:-}" in
  otelCollector)      DEPLOY_NAME="otel-collector" ;;
  telemetryProcessor) DEPLOY_NAME="telemetry-processor" ;;
  codeRunner)         DEPLOY_NAME="code-runner" ;;
  workers)            DEPLOY_NAME="worker-default" ;;
  "")                 DEPLOY_NAME="" ;;
  *)                  DEPLOY_NAME="$SERVICE" ;;
esac
RESOURCE=()
if [ -n "$DEPLOY_NAME" ]; then
  RESOURCE=(--resource "apps:Deployment:$DEPLOY_NAME")
  echo "Targeting apps:Deployment:$DEPLOY_NAME"
else
  echo "Targeting the whole application"
fi
SYNC_RESOURCE=("${RESOURCE[@]}")
if [ "$DEPLOY_NAME" = "backend" ]; then
  SYNC_RESOURCE=()
  echo "Syncing the whole application, so the migrations run first"
fi

argo() {
  argocd "$@" --server "$ARGOCD_SERVER" --auth-token "$ARGOCD_AUTH_TOKEN" --grpc-web
}

export KUBECONFIG="${KUBECONFIG:-${RUNNER_TEMP:-/tmp}/kubeconfig}"

# Print when the running operation started, if it waits for a backend-migrate Job
# that does not exist or is being deleted (ArgoCD's finalizer can hold it there).
# Any other answer, including no access, counts as "not lost".
lost_migration() {
  local started job
  started=$(kubectl -n argocd get application "$APP" -o json 2>/dev/null | jq -r '
    .status.operationState // {}
    | select(.phase == "Running")
    | select(.message // "" | startswith("waiting for completion of hook batch/Job/backend-migrate"))
    | .startedAt') || return 1
  [ -n "$started" ] || return 1
  if job=$(kubectl -n rhesis get job backend-migrate -o jsonpath='{.metadata.deletionTimestamp}' 2>&1); then
    [[ "$job" =~ ^[0-9]{4}-[0-9T:-]+Z$ ]] || return 1
  else
    grep -q "(NotFound)" <<<"$job" || return 1
  fi
  echo "$started"
}

# When ArgoCD retries a sync it replaces the hook's Job. It can delete the old one,
# never create the new one, and then wait forever, which blocks every later deploy
# (dev, 2026-12-31, ArgoCD 3.2.1). Succeeds if it cancelled such an operation.
cancel_lost_migration() {
  local started
  started=$(lost_migration) || return 1
  # Look twice: the Job is also missing for a moment while it is being replaced.
  sleep 30
  [ "$(lost_migration)" = "$started" ] || return 1
  echo "::warning::ArgoCD waits for a backend-migrate Job that is gone. Cancelling the sync from $started."
  # The test ops keep this from cancelling an operation that started in between.
  kubectl -n argocd patch application "$APP" --type json -p "[
    {\"op\": \"test\", \"path\": \"/status/operationState/startedAt\", \"value\": \"$started\"},
    {\"op\": \"test\", \"path\": \"/status/operationState/phase\", \"value\": \"Running\"},
    {\"op\": \"replace\", \"path\": \"/status/operationState/phase\", \"value\": \"Terminating\"}]"
}

# Up to 10 minutes.
wait_for_operation() {
  for _ in $(seq 1 10); do
    if argo app wait "$APP" --operation --timeout 60; then return; fi
    if cancel_lost_migration; then return; fi
  done
}

# Setting the tags starts ArgoCD's own auto-sync, so "another operation" is
# expected. ComparisonError / deadline errors are ArgoCD failing to compute
# health in time (nightly deploy-all, 2026-11-19), not a bad deploy. Between
# attempts, wait on the in-flight operation itself rather than a fixed sleep:
# run 34803006754 gave up after 5x30s while the blocking operation finished 7s
# later.
#
# "code = Unavailable" is an ArgoCD component that can't be reached, usually while
# its pod moves to another node. Nothing is in flight to wait on then, so that one
# does get a fixed sleep.
UNAVAILABLE="code = Unavailable|connection refused"
# How ArgoCD 3.4 and later report a lost Job.
LOST_JOB="backend-migrate is missing"

# A sync waits on the backend-migrate PreSync hook, so it has to outlast that
# Job's own activeDeadlineSeconds (charts/rhesis/values.yaml). That cap is what
# is meant to fail a stuck upgrade; a shorter timeout here pre-empts it and
# calls a healthy migration dead. At 300s run 50284110404 gave up on a 343s
# migration that went on to succeed 51s later.
SYNC_TIMEOUT=2400

for attempt in $(seq 1 5); do
  EXIT_CODE=0
  OUTPUT=$(argo app sync "$APP" --timeout "$SYNC_TIMEOUT" "${SYNC_RESOURCE[@]}" 2>&1) || EXIT_CODE=$?
  echo "$OUTPUT"
  [ "$EXIT_CODE" -eq 0 ] && break
  # This sync may be the one that lost its Job.
  if [ "$attempt" -lt 5 ] && cancel_lost_migration; then continue; fi
  if ! grep -qiE "another operation|ComparisonError|context deadline exceeded|$LOST_JOB|$UNAVAILABLE" <<<"$OUTPUT"; then
    echo "Non-retryable error — failing fast."
    exit 1
  fi
  if [ "$attempt" -eq 5 ]; then
    echo "All 5 sync attempts failed."
    exit 1
  fi
  if grep -qiE "$UNAVAILABLE" <<<"$OUTPUT"; then
    echo "Attempt $attempt failed (ArgoCD unavailable) — retrying in 30s..."
    sleep 30
    continue
  fi
  echo "Attempt $attempt failed — waiting for any running operation to finish..."
  wait_for_operation
done

argo app wait "$APP" --health --timeout 1200 "${RESOURCE[@]}"
