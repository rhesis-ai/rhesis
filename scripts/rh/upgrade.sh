#!/bin/bash
# The release scenarios on the last release's images: ./rh scenarios --from upgrade seeds that
# release and upgrades it to this checkout; ./rh scenarios --install runs a new user's ./rh start.

UPGRADE_DB="rhesis-db"
UPGRADE_DATA_BROKEN=""
UPGRADE_YES=false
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
            -e DEFAULT_GENERATION_MODEL -e DEFAULT_EVALUATION_MODEL -e DEFAULT_EMBEDDING_MODEL \
            -e DEFAULT_EXECUTION_MODEL -e GOOGLE_APPLICATION_CREDENTIALS -e VERTEX_AI_LOCATION \
            -e VERTEX_AI_EMBEDDING_LOCATION -e GEMINI_API_KEY -e GOOGLE_API_KEY -e OPENAI_API_KEY \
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

    # The migrations run where .env points, so that has to be the database emptied here.
    grep -qE "^DB_NAME=\"?$UPGRADE_DB\"?\$" "$SCRIPT_DIR/apps/backend/.env" \
        && grep -qE "^DB_PORT=\"?$DEV_POSTGRES_PORT\"?\$" "$SCRIPT_DIR/apps/backend/.env" \
        || die "apps/backend/.env doesn't point at this checkout's $UPGRADE_DB on port $DEV_POSTGRES_PORT" "Run: ./rh dev init"
    # Before anything is emptied, so a failed download changes nothing.
    note "   pulling release $version's images"
    local role
    for role in backend worker; do
        docker pull -q "ghcr.io/rhesis-ai/$role:$version" >/dev/null || die "Could not pull the $version $role image"
    done
    if [ "$UPGRADE_YES" != true ]; then
        warn "This deletes everything in this checkout's dev database and redis ($DEV_POSTGRES_CONTAINER)."
        confirm "Continue?" || die "Nothing was changed" "Pass --yes to run it without asking, in a checkout made for this"
    fi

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

# A new user's install, as the Quick Start CI runs it: a clean copy of this checkout, ./rh start
# on the last release's images (a release branch pins images not yet published), ./rh check.
# Its own compose project and free ports, so it leaves any Quick Start of yours alone.
install_check() {
    local version dir="$SCENARIOS_DIR/out/install" rc=0
    version=$(release_version) || exit 1
    export RHESIS_VERSION="$version" RHESIS_QUICKSTART_PROJECT="${RHESIS_DEV_PREFIX}-install"
    head1 "Install check: ./rh start on release $version's images"
    docker compose -p "$RHESIS_QUICKSTART_PROJECT" down -v >/dev/null 2>&1
    # shellcheck disable=SC2064  # expanded now: the locals are gone when it fires
    trap "docker compose -p '$RHESIS_QUICKSTART_PROJECT' down -v >/dev/null 2>&1; rm -rf '$dir'" EXIT
    rm -rf "$dir" && mkdir -p "$dir"
    # Tracked and new files as they are on disk, nothing gitignored (no .env files, no state).
    (cd "$SCRIPT_DIR" && git ls-files -z -co --exclude-standard | tar --null -T - -cf - 2>/dev/null) \
        | tar -x -C "$dir" || die "Could not copy this checkout"
    (cd "$dir" && ./rh start </dev/null && ./rh check) || rc=$?
    [ "$rc" = 0 ] || docker compose -p "$RHESIS_QUICKSTART_PROJECT" logs --tail 40
    [ "$rc" = 0 ] || die "A new install of release $version on this checkout's config failed" "See the output above"
    ok "./rh start on release $version's images installs and answers"
}
