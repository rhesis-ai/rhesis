#!/bin/bash
# ./rh scenarios --from upgrade: seed the last release on its images, then upgrade it to this
# checkout.

UPGRADE_DB="rhesis-db"
UPGRADE_DATA_BROKEN=""
CANDIDATE_STARTED=""

# The last platform release, asked of the release tool itself.
release_version() {
    local version
    version=$(cd "$SCRIPT_DIR/.github" && python3 -c \
        'from release_tools.git_ops import get_last_tag; print((get_last_tag("platform") or "")[1:])')
    [ -n "$version" ] || die "No release tag (v1.2.3) in this checkout" "Fetch them: git fetch origin --tags" >&2
    echo "$version"
}

# The release's backend or worker image on this checkout's postgres and redis. Secrets pass by
# name from apps/backend/.env, so they never reach the command line.
run_release_container() {
    local role="$1" version="$2" storage
    shift 2
    storage="$(python3 -c 'import tempfile; print(tempfile.gettempdir())')/rhesis-files"
    mkdir -p "$storage"
    (
        set -a
        # shellcheck source=/dev/null
        . "$SCRIPT_DIR/apps/backend/.env"
        set +a
        docker run -d --name "${RHESIS_DEV_PREFIX}-release-$role" \
            --add-host host.docker.internal:host-gateway \
            -v "$storage:/tmp/rhesis-files" \
            -e BACKEND_ENV=development -e QUICK_START=true -e OTEL_RHESIS_TELEMETRY_ENABLED=false \
            -e DB_HOST=host.docker.internal -e DB_PORT="$DEV_POSTGRES_PORT" -e DB_NAME="$UPGRADE_DB" \
            -e APP_DB_USER -e APP_DB_PASS -e DB_ENCRYPTION_KEY -e JWT_SECRET_KEY -e SESSION_SECRET_KEY \
            -e BROKER_URL="redis://:rhesis-redis-pass@host.docker.internal:$DEV_REDIS_PORT/0" \
            -e CELERY_RESULT_BACKEND="redis://:rhesis-redis-pass@host.docker.internal:$DEV_REDIS_PORT/1" \
            -e FRONTEND_URL -e RHESIS_CONNECTOR_DISABLED=true \
            "$@" "ghcr.io/rhesis-ai/$role:$version" >/dev/null
    ) || die "Could not start the $version $role image"
}

# Keeps their logs in out/logs, for a seed that failed on the release.
stop_release_containers() {
    local role name
    for role in backend worker; do
        name="${RHESIS_DEV_PREFIX}-release-$role"
        docker logs "$name" >"$SCENARIOS_LOGS/release-$role.log" 2>&1 || continue
        docker rm -f "$name" >/dev/null 2>&1
    done
}

# Only what upgrade_start started: it refused to run while either was up. Docker's own
# listener is skipped, since killing it takes Docker down.
stop_candidate() {
    [ -n "$CANDIDATE_STARTED" ] || return 0
    local pid pids
    for pid in $(lsof -nP -iTCP:"$DEV_BACKEND_PORT" -sTCP:LISTEN -t 2>/dev/null); do
        ps -o comm= -p "$pid" | grep -qi docker || kill "$pid" 2>/dev/null
    done
    pids=$(celery_worktree_pids)
    # shellcheck disable=SC2086
    [ -n "$pids" ] && kill $pids 2>/dev/null
    return 0
}

# Empty database -> the last release -> its seed -> this checkout's migrations on that data ->
# this checkout's backend and worker, which run_scenarios then seeds and tests as usual.
upgrade_start() {
    local version log="$SCENARIOS_LOGS/upgrade-migrate.log" previous_seed="$SCENARIOS_DIR/seed/previous.py"
    version=$(release_version) || exit 1
    step "Upgrade start: release $version, then this checkout"
    listening "$DEV_BACKEND_PORT" \
        && die "Something already answers on the backend port $DEV_BACKEND_PORT" \
            "--from upgrade starts the backend and worker itself: stop ./rh dev backend and worker first"
    [ -z "$(celery_worktree_pids)" ] \
        || die "This checkout's worker is running" "Stop ./rh dev worker first; the release's worker takes its place"
    dev_container_running "$DEV_POSTGRES_CONTAINER" || die "Postgres is not running" "Run: ./rh dev up"

    note "   emptying $UPGRADE_DB and redis"
    docker exec "$DEV_POSTGRES_CONTAINER" psql -q -U rhesis-user -d postgres \
        -c "DROP DATABASE IF EXISTS \"$UPGRADE_DB\" WITH (FORCE)" -c "CREATE DATABASE \"$UPGRADE_DB\"" \
        || die "Could not empty the database"
    docker exec "$DEV_REDIS_CONTAINER" redis-cli -a rhesis-redis-pass --no-auth-warning FLUSHALL >/dev/null
    rm -f "$SCENARIOS_STATE"

    note "   starting release $version's backend and worker"
    stop_release_containers
    trap 'stop_helpers; stop_release_containers; stop_candidate' EXIT
    run_release_container backend "$version" -p "$DEV_BACKEND_PORT:8080"
    run_release_container worker "$version" -e WORKER_LAYOUT=combined -e CELERY_WORKER_CONCURRENCY=4
    for _ in $(seq 1 180); do
        curl -sf -o /dev/null "$BACKEND_URL/health" && break
        sleep 2
    done
    curl -sf -o /dev/null "$BACKEND_URL/health" || {
        docker logs --tail 40 "${RHESIS_DEV_PREFIX}-release-backend"
        die "Release $version's backend did not start"
    }

    step "Seeding release $version through its own API"
    (cd "$SCRIPT_DIR/apps/backend" && uv run python "$previous_seed" seed) \
        || die "Seeding release $version failed" "See the output above"
    stop_release_containers

    step "Migrating release $version's data to this checkout"
    if ! (cd "$SCRIPT_DIR/apps/backend" && set -a && . ./.env && set +a && ./migrate.sh) >"$log" 2>&1; then
        tail -40 "$log"
        die "The migration from release $version failed" "Full output: $log"
    fi
    note "   $(grep -c "Running upgrade" "$log") migrations ran; output in $log"

    step "Starting this checkout's backend and worker"
    CANDIDATE_STARTED=1
    start_helper backend "$DEV_BACKEND_PORT" /health "$SCRIPT_DIR" ./rh dev backend
    start_helper worker "" "" "$SCRIPT_DIR" ./rh dev worker
    (cd "$SCRIPT_DIR/apps/backend" && uv run python "$previous_seed" localize) \
        || die "Could not point the release's endpoints and judge at localhost" "See the output above"
    # The scenarios still run; run_scenarios fails at the end.
    # shellcheck disable=SC2034  # run_scenarios reads it
    (cd "$SCRIPT_DIR/apps/backend" && uv run python "$previous_seed" check) \
        || UPGRADE_DATA_BROKEN="Release $version's data did not read back whole after the upgrade"
}
