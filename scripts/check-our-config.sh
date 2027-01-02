#!/usr/bin/env bash
# Fails when a file names a project, bucket or address of our own dev, stg or prd environment.
# That config belongs in our private deployment repository.
set -euo pipefail

# Plain rhesis-dev is fine: it prefixes the containers of ./rh dev.
pattern='rhesis-dev-[0-9]+|rhesis-(stg|prd)|sources-rhesis-|rhesis-platform-admin|(dev|stg|prd)-[a-z-]+\.rhesis\.ai'

if git grep -nIE "$pattern" -- ':!*CHANGELOG.md' ':!docs/content/changelog.mdx' ':!scripts/check-our-config.sh'; then
  echo "Move these to the deployment repository, or use a placeholder such as example.com." >&2
  exit 1
fi
