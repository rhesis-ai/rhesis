#!/bin/bash
# Service launchers for ./rh dev <service>, plus ./rh test.

CELERY_WORKER_CONCURRENCY="${CELERY_WORKER_CONCURRENCY:-4}"
CELERY_WORKER_PREFETCH_MULTIPLIER="${CELERY_WORKER_PREFETCH_MULTIPLIER:-1}"
# trace-ingest runs in its own process, as in the worker image: short tasks need a deep
# prefetch to keep threads busy (see apps/worker/start.sh).
CELERY_INGEST_CONCURRENCY="${CELERY_INGEST_CONCURRENCY:-4}"
CELERY_INGEST_PREFETCH_MULTIPLIER="${CELERY_INGEST_PREFETCH_MULTIPLIER:-8}"

# Ports come from ports.sh, which ./rh sources ahead of this file.

# Mirrors apps/backend/Dockerfile build-backend. EE is included because deployed
# images ship it by default and gate it at runtime on the license.
BACKEND_UV_EXTRAS="--extra all --extra cpu --extra ee"

sync_backend_venv() {
    check_uv
    info "Syncing backend venv (uv sync ${BACKEND_UV_EXTRAS})..."
    # shellcheck disable=SC2086
    uv sync $BACKEND_UV_EXTRAS || die "Error: uv sync failed"
}

# Developer licenses are signed with a key that images don't trust by default.
trust_dev_license_key() {
    local key_file="$SCRIPT_DIR/ee/backend/license-keys/rhesis-nonprod-v2.pem"
    [ -z "${RHESIS_LICENSE_PUBLIC_KEY:-}" ] || return 0
    # The worker doesn't let .env replace exported variables, so leave a key set there alone.
    ! grep -qsE '^(export )?RHESIS_LICENSE_PUBLIC_KEY=.' "$DEV_BACKEND_ENV" || return 0
    [ -f "$key_file" ] || return 0
    RHESIS_LICENSE_PUBLIC_KEY="$(cat "$key_file")"
    export RHESIS_LICENSE_PUBLIC_KEY
}

# ============================================================================
# Backend
# ============================================================================

start_backend() {
    echo -e "${GREEN}Starting Rhesis Backend...${NC}"
    cd_or_die "$SCRIPT_DIR/apps/backend" "Backend"

    sync_backend_venv

    # shellcheck disable=SC1091
    source .venv/bin/activate || die "Error: Failed to activate virtual environment"
    ok "Python environment activated"

    # Backgrounded because it polls /health itself; it exits after seeding or a
    # timeout, so the foreground server below is never blocked.
    ( seed_dev_resources ) &

    trust_dev_license_key
    use_dev_code_runner
    [ -f "start.sh" ] || die "Error: Backend start.sh not found"
    ./start.sh
}

# ============================================================================
# Frontend, docs, mocks — all just wrap a start.sh
# ============================================================================

start_frontend() {
    echo -e "${GREEN}Starting Rhesis Frontend...${NC}"
    # The npm script passes PORT to next dev as -p.
    export PORT="$DEV_FRONTEND_PORT"
    # next dev can't proxy /ws, so the browser goes to the backend port directly.
    export WS_URL="${WS_URL:-ws://localhost:${DEV_BACKEND_PORT}/ws}"
    run_start_script apps/frontend "Frontend"
}

start_docs() {
    echo -e "${GREEN}Starting Rhesis Documentation...${NC}"
    run_start_script docs/src "Documentation"
}

start_mock_llm() {
    echo -e "${GREEN}Starting Mock LLM...${NC}"
    check_uv
    run_start_script apps/developer-tools "developer-tools" mock_llm/start.sh
}

start_mock_chatbot() {
    echo -e "${GREEN}Starting Mock Chatbot...${NC}"
    check_uv
    run_start_script apps/developer-tools "developer-tools" mock_chatbot/start.sh
}

# ============================================================================
# Chatbot
# ============================================================================

announce_uvicorn() {
    local port="$1"
    echo -e "${BLUE}Service will be available at: http://localhost:${port}${NC}"
    echo -e "${BLUE}API docs will be available at: http://localhost:${port}/docs${NC}"
    step "Press Ctrl+C to stop the service"
    echo ""
}

start_chatbot() {
    echo -e "${GREEN}Starting Rhesis Chatbot...${NC}"
    cd_or_die "$SCRIPT_DIR/apps/chatbot" "Chatbot"

    echo -e "${GREEN}Starting Chatbot service...${NC}"
    announce_uvicorn "$DEV_CHATBOT_PORT"

    exec uv run uvicorn client:app --host 0.0.0.0 --port "$DEV_CHATBOT_PORT" --reload
}

# ============================================================================
# Polyphemus
# ============================================================================

pip_install_editable() {
    local target="$1"
    local label="$2"
    step "Installing ${label}..."
    uv pip install -e "$target" || die "Error: Failed to install ${label}"
}

start_polyphemus() {
    echo -e "${GREEN}Starting Rhesis Polyphemus...${NC}"
    cd_or_die "$SCRIPT_DIR" "Script"

    if [ ! -d ".venv" ]; then
        step "Creating virtual environment..."
        uv venv || die "Error: Failed to create virtual environment"
    fi

    # shellcheck disable=SC1091
    source .venv/bin/activate || die "Error: Failed to activate virtual environment"

    # Order matters — polyphemus resolves only once these three are in place.
    step "Installing SDK with HuggingFace support..."
    uv pip install -e "sdk[huggingface]" || die "Error: Failed to install SDK"
    pip_install_editable penelope "Penelope"
    pip_install_editable apps/backend "Backend"
    pip_install_editable apps/polyphemus "Polyphemus"

    echo -e "${GREEN}Starting Polyphemus service...${NC}"
    announce_uvicorn "$DEV_POLYPHEMUS_PORT"

    exec uvicorn rhesis.polyphemus.main:app --host 0.0.0.0 --port "$DEV_POLYPHEMUS_PORT" --reload
}

# ============================================================================
# Code runner
# ============================================================================

# Where the backend and the worker find the one ./rh dev code-runner starts.
use_dev_code_runner() {
    export CODE_RUNNER_URL="${CODE_RUNNER_URL:-http://localhost:${DEV_CODE_RUNNER_PORT}}"
}

# Always in Docker: it needs Linux. It keeps a network so the port can be published.
start_code_runner() {
    echo -e "${GREEN}Starting Rhesis Code Runner...${NC}"
    docker build -t rhesis-code-runner:dev "$SCRIPT_DIR/apps/code-runner" \
        || die "Error: Failed to build the code runner"
    echo -e "${BLUE}Service will be available at: http://localhost:${DEV_CODE_RUNNER_PORT}${NC}"
    exec docker run --rm --name rhesis-dev-code-runner \
        -p "127.0.0.1:${DEV_CODE_RUNNER_PORT}:8080" -e CODE_RUNNER_ALLOW_NETWORK=true \
        --read-only --cap-drop ALL --security-opt no-new-privileges \
        --pids-limit 256 --memory 1g rhesis-code-runner:dev
}

# ============================================================================
# Celery worker + Flower
# ============================================================================

FLOWER_PID=""
WORKER_PID=""
INGEST_WORKER_PID=""

# Matching on the app alone would hit every checkout's worker, so the worker
# carries this tag in its -n node name and Flower is found by its port.
CELERY_WORKER_TAG="${RHESIS_WORKTREE_NAME:-main}"
CELERY_WORKER_PATTERN="(worker|ingest)@[^ ]*-${CELERY_WORKER_TAG}-[0-9a-f]{8}"
CELERY_FLOWER_PATTERN="flower.*--port=${DEV_FLOWER_PORT}([^0-9]|\$)"

celery_worktree_pids() {
    { pgrep -f "$CELERY_WORKER_PATTERN"; pgrep -f "$CELERY_FLOWER_PATTERN"; } 2>/dev/null | sort -u
}

# TERM first so in-flight tasks can finish; KILL only for stragglers.
stop_existing_celery() {
    step "Checking for existing Celery workers (worktree ${CELERY_WORKER_TAG})..."
    local pids
    pids=$(celery_worktree_pids)
    if [ -z "$pids" ]; then
        info "No existing workers found"
        return 0
    fi

    step "Stopping existing Celery workers..."
    # shellcheck disable=SC2086
    kill -TERM $pids 2>/dev/null || true

    local _
    for _ in {1..10}; do
        [ -z "$(celery_worktree_pids)" ] && break
        sleep 1
    done

    pids=$(celery_worktree_pids)
    if [ -n "$pids" ]; then
        warn "Workers did not stop gracefully — forcing"
        # shellcheck disable=SC2086
        kill -9 $pids 2>/dev/null || true
        sleep 1
    fi

    ok "Existing workers stopped"
}

cleanup_worker_stack() {
    local pid
    for pid in "${WORKER_PID:-}" "${INGEST_WORKER_PID:-}"; do
        if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
            echo -e "\n${YELLOW}Stopping Celery worker (PID ${pid})...${NC}"
            kill -TERM "$pid" 2>/dev/null || true
            wait "$pid" 2>/dev/null || true
        fi
    done
    if [ -n "${FLOWER_PID:-}" ] && kill -0 "$FLOWER_PID" 2>/dev/null; then
        step "Stopping Flower (PID ${FLOWER_PID})..."
        kill -TERM "$FLOWER_PID" 2>/dev/null || true
        wait "$FLOWER_PID" 2>/dev/null || true
    fi
}

start_worker() {
    echo -e "${GREEN}Starting Rhesis Worker...${NC}"

    stop_existing_celery

    step "Clearing Python cache..."
    cd_or_die "$SCRIPT_DIR" "Script"
    find apps/backend -type d -name __pycache__ -exec rm -rf {} + 2>/dev/null
    find apps/backend -type f -name "*.pyc" -delete 2>/dev/null
    ok "Cache cleared"

    cd_or_die "$SCRIPT_DIR/apps/backend" "Backend"
    sync_backend_venv

    local log_file="$SCRIPT_DIR/celery.log"
    echo -e "${GREEN}Starting new Celery worker...${NC}"
    echo -e "${BLUE}Logs will be written to: ${log_file}${NC}"
    step "Press Ctrl+C to stop the worker and Flower"
    echo ""

    # Run from the backend venv: apps/worker has no Python deps of its own, and
    # the Docker worker likewise reuses the backend image.
    export PYTHONPATH="${SCRIPT_DIR}/apps/backend/src${PYTHONPATH:+:$PYTHONPATH}"
    trust_dev_license_key
    use_dev_code_runner

    trap 'cleanup_worker_stack; exit 130' INT
    trap 'cleanup_worker_stack; exit 143' TERM

    echo -e "${GREEN}Starting Flower (Celery monitor)...${NC}"
    # RHESIS_PROCESS_ROLE becomes the Postgres application_name, so
    # pg_stat_activity says which process holds which connection. Without it
    # both of these connect as the bare default and a leaked transaction cannot
    # be traced back to its owner -- same reason apps/worker/start.sh sets it.
    RHESIS_PROCESS_ROLE=rhesis-dev-flower \
        uv run celery -A rhesis.backend.worker.app flower --port="$DEV_FLOWER_PORT" &
    FLOWER_PID=$!
    echo -e "${BLUE}Flower dashboard: http://127.0.0.1:${DEV_FLOWER_PORT}/${NC}"
    echo -e "${BLUE}Override the port with: ${WHITE}DEV_FLOWER_PORT=<port> ./rh dev worker${NC}"
    echo ""

    # The tag makes the worker findable per checkout; UUID suffix so rapid
    # restarts cannot collide: worker@server1-main-a1b2c3d4
    local worker_uuid
    worker_uuid=$(python3 -c "import uuid; print(str(uuid.uuid4())[:8])")
    export CELERY_WORKER_NAME="worker@$(hostname)-${CELERY_WORKER_TAG}-${worker_uuid}"
    ok "CELERY_WORKER_NAME set to: ${CELERY_WORKER_NAME}"

    # -n puts the node name in the command line, where pgrep can see it.
    RHESIS_PROCESS_ROLE=rhesis-dev-worker \
        uv run celery -A rhesis.backend.worker.app worker \
        -n "$CELERY_WORKER_NAME" \
        --pool threads \
        --loglevel=DEBUG \
        --queues=test-runs,long-jobs,trace-eval,quick-tasks,cpu-bound,maintenance,architect,celery,execution,telemetry \
        --concurrency="${CELERY_WORKER_CONCURRENCY}" \
        --prefetch-multiplier="${CELERY_WORKER_PREFETCH_MULTIPLIER}" \
        --optimization=fair &
    WORKER_PID=$!

    RHESIS_PROCESS_ROLE=rhesis-dev-ingest \
        uv run celery -A rhesis.backend.worker.app worker \
        -n "ingest@$(hostname)-${CELERY_WORKER_TAG}-${worker_uuid}" \
        --pool threads \
        --loglevel=DEBUG \
        --queues=trace-ingest \
        --concurrency="${CELERY_INGEST_CONCURRENCY}" \
        --prefetch-multiplier="${CELERY_INGEST_PREFETCH_MULTIPLIER}" \
        --optimization=fair &
    INGEST_WORKER_PID=$!

    # Either process exiting ends the stack, so a dead ingest worker isn't missed.
    # (Polled: macOS ships bash 3.2, which has no wait -n.)
    while kill -0 "$WORKER_PID" 2>/dev/null && kill -0 "$INGEST_WORKER_PID" 2>/dev/null; do
        sleep 2
    done
    local worker_rc
    if kill -0 "$WORKER_PID" 2>/dev/null; then
        wait "$INGEST_WORKER_PID"
    else
        wait "$WORKER_PID"
    fi
    worker_rc=$?
    cleanup_worker_stack
    exit "$worker_rc"
}

# ============================================================================
# Tests
# ============================================================================

test_frontend() {
    echo -e "${GREEN}Running Frontend Tests...${NC}"
    cd_or_die "$SCRIPT_DIR/apps/frontend" "Frontend"

    if [ ! -d "node_modules" ]; then
        step "Installing dependencies first..."
        npm install || die "Error: Failed to install dependencies"
    fi

    info "Executing tests..."
    npm test || die "Error: Tests failed"

    ok "Frontend tests completed!"
}
