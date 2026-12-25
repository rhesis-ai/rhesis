#!/usr/bin/env bash
#
# Fails if the ArgoCD sync timeout is not longer than the backend-migrate Job's
# activeDeadlineSeconds. A sync waits on that Job as a PreSync hook, so when the
# sync gives up first it fails a deploy the cluster is still running, and the
# Job's own cap never gets to decide. Run 50284110404 failed that way:
# the sync gave up at 300s and the migration succeeded 51s later, having used
# 343s of its 900s cap.
#
# Used by the `kubernetes` job in .github/workflows/lint.yml.
# Locally: scripts/check-deploy-timeouts.sh

set -euo pipefail

REPO_ROOT=$(git rev-parse --show-toplevel)
cd "$REPO_ROOT"

SYNC_SCRIPT=.github/scripts/argocd-sync.sh

sync_timeout=$(grep -oE '^SYNC_TIMEOUT=[0-9]+' "$SYNC_SCRIPT" | cut -d= -f2) || true
if [[ -z "$sync_timeout" ]]; then
  echo "Could not read SYNC_TIMEOUT from $SYNC_SCRIPT." >&2
  exit 1
fi

FAILED=0

for env in dev stg prd; do
  # Render rather than grep values.yaml, so a per-env override is caught too.
  deadline=$(
    helm template rhesis charts/rhesis -f "charts/rhesis/values-$env.yaml" \
      --show-only templates/backend/migrate-job.yaml \
      | grep -oE '^  activeDeadlineSeconds: [0-9]+' | awk '{print $2}'
  ) || true

  if [[ -z "$deadline" ]]; then
    echo "[$env] could not read activeDeadlineSeconds from the migrate Job." >&2
    FAILED=1
    continue
  fi

  if [[ "$sync_timeout" -le "$deadline" ]]; then
    echo "[$env] sync timeout ${sync_timeout}s does not outlast the migrate Job's ${deadline}s cap." >&2
    FAILED=1
  else
    echo "[$env] OK: sync timeout ${sync_timeout}s outlasts the migrate Job's ${deadline}s cap."
  fi
done

if [[ "$FAILED" -ne 0 ]]; then
  echo "Raise SYNC_TIMEOUT in $SYNC_SCRIPT above the Job's activeDeadlineSeconds, or lower that cap." >&2
  exit 1
fi
