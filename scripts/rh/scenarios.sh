#!/bin/bash
# ./rh scenarios: the release scenario suite (tests/scenarios) against this checkout's dev stack.
# Ports come from ports.sh, which ./rh sources ahead of this file.

SCENARIOS_DIR="$SCRIPT_DIR/tests/scenarios"
SCENARIOS_LOGS="$SCENARIOS_DIR/out/logs"
SCENARIOS_STATE="$SCENARIOS_DIR/out/state/seed.json"
SCENARIO_PIDS=()

scenarios_usage() {
    cat <<EOF
Usage: ./rh scenarios [--tier core|full|full-only] [--from fresh|upgrade] [--only <ids>] [--seed] [--run <name>] [--yes]
       ./rh scenarios --install

  --tier core   Deterministic scenarios only: mock judge, stubs, no real model (default)
  --tier full   Core plus the scenarios that need the stack's real model
  --tier full-only  Only the real-model scenarios (after a core run)
  --only T1,R2  Run only these scenario ids
  --seed        Seed the stack first (done automatically when it was never seeded)
  --run <name>  Name of the output folder under tests/scenarios/out (default: <tier>-<time>)
  --from upgrade  Run on the last release's data, upgraded to this checkout (empties the database, after asking)
  --yes         Don't ask before emptying the database
  --install     Only check a new user's ./rh start on the last release's images

Needs ./rh dev up plus ./rh dev backend, worker and frontend running in this checkout.
--from upgrade needs the backend and worker stopped, since it starts its own. --install needs nothing.
See tests/scenarios/README.md.
EOF
}

scenario_url() { echo "http://localhost:$1"; }

listening() { lsof -nP -iTCP:"$1" -sTCP:LISTEN >/dev/null 2>&1; }

# Start a helper in the background and wait until its health URL answers. A helper already
# answering on its port is reused (a rerun); anything else on that port stops the run.
# Logs go to out/logs/<name>.log. With no port, the helper is only started.
start_helper() {
    local name="$1" port="$2" health="$3" dir="$4"
    shift 4
    if [ -n "$port" ] && listening "$port"; then
        curl -sf -o /dev/null "http://localhost:$port$health" \
            || die "Port $port is taken by something that isn't the $name" "Free it or set the port in scripts/rh/ports.sh"
        note "   $name already running on $port"
        return
    fi
    (cd "$dir" && nohup "$@" >"$SCENARIOS_LOGS/$name.log" 2>&1 </dev/null) &
    SCENARIO_PIDS+=($!)
    disown $!
    [ -n "$port" ] || return 0
    for _ in $(seq 1 90); do
        curl -sf -o /dev/null "http://localhost:$port$health" && { note "   $name on $port"; return; }
        sleep 1
    done
    die "$name did not start on port $port" "See $SCENARIOS_LOGS/$name.log"
}

stop_helpers() {
    local pid
    for pid in "${SCENARIO_PIDS[@]}"; do
        pkill -TERM -P "$pid" 2>/dev/null
        kill "$pid" 2>/dev/null
    done
}

# A value from the seed state. Keys go only into a child's environment, never to the terminal.
seed_value() {
    python3 -c 'import json,sys; d=json.load(open(sys.argv[1]))
for k in sys.argv[2:]: d=d[k]
print(d)' "$SCENARIOS_STATE" "$@"
}

seed_phase() {
    (cd "$SCRIPT_DIR/apps/backend" && uv run python "$SCENARIOS_DIR/seed/seed.py" "$@") \
        || die "Seeding failed ($*)" "See the output above; the seed is safe to run again"
}

# Wait until an SDK endpoint with this name exists and the project's connector is live: the row
# stays from earlier runs, so it alone doesn't prove the app connected.
wait_registered() {
    local name="$1" project auth
    project=$(seed_value projects P)
    auth=(-H "Authorization: Bearer rh-local-token" -H "X-Project-Id: $project")
    for _ in $(seq 1 60); do
        if curl -sf "${auth[@]}" "$BACKEND_URL/endpoints/?\$filter=name%20eq%20'$name'&limit=1" | grep -q "\"$name\"" \
            && curl -sf "${auth[@]}" "$BACKEND_URL/connector/status/$project?environment=production" | grep -q '"connected":true'; then
            return 0
        fi
        sleep 2
    done
    return 1
}

# Seeded state from a database that was since reset would point at rows that are gone.
seed_is_current() {
    [ -f "$SCENARIOS_STATE" ] || return 1
    curl -sf -o /dev/null -H "Authorization: Bearer rh-local-token" "$BACKEND_URL/projects/$(seed_value projects P)"
}

# Settings the suite needs in apps/backend/.env: mail goes to the mail catcher, never out;
# usage quotas are enforced (R10); passwords aren't checked against an outside service; rate
# limits are off, since each run signs up more accounts than they allow in an hour. The seed
# issues its own enterprise licence, so the backend trusts a key pair made here for this checkout.
STACK_MARK="# ./rh scenarios settings"
SCENARIOS_KEYS="$SCENARIOS_DIR/out/keys"

# One half of the licence key pair, made on first use. It only works on this local stack.
licence_key() {
    if [ ! -s "$SCENARIOS_KEYS/public.pem" ]; then
        mkdir -p "$SCENARIOS_KEYS"
        (cd "$SCRIPT_DIR/apps/backend" && uv run python - "$SCENARIOS_KEYS") <<'PY' || die "Could not make the licence key pair"
import sys
from pathlib import Path

from cryptography.hazmat.primitives import serialization as s
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

out, key = Path(sys.argv[1]), Ed25519PrivateKey.generate()
private = out / "private.pem"
private.touch(mode=0o600)
private.write_bytes(key.private_bytes(s.Encoding.PEM, s.PrivateFormat.PKCS8, s.NoEncryption()))
(out / "public.pem").write_bytes(
    key.public_key().public_bytes(s.Encoding.PEM, s.PublicFormat.SubjectPublicKeyInfo)
)
PY
    fi
    cat "$SCENARIOS_KEYS/$1.pem"
}

stack_settings() {
    printf '%s\n' "$STACK_MARK" USAGE_QUOTAS_ENABLED=true SMTP_HOST=127.0.0.1 "SMTP_PORT=$SCENARIO_MAIL_PORT" \
        SMTP_USER=scenarios SMTP_PASSWORD=scenarios PASSWORD_CHECK_BREACHED=false RATELIMIT_ENABLED=false \
        "RHESIS_LICENSE_PRIVATE_KEY=\"$(licence_key private)\"" "RHESIS_LICENSE_PUBLIC_KEY=\"$(licence_key public)\"" \
        "$STACK_MARK end"
}

# Write the settings block at the end of apps/backend/.env (later lines win). Returns 3 when it
# changed the file: the running backend and worker still have the old settings.
write_stack_settings() {
    python3 - "$SCRIPT_DIR/apps/backend/.env" "$(stack_settings)" <<'PY'
import sys
path, block = sys.argv[1], sys.argv[2].splitlines()
lines = open(path).read().splitlines()
if block[0] in lines and block[-1] in lines:
    i, j = lines.index(block[0]), lines.index(block[-1])
    if lines[i : j + 1] == block:
        sys.exit(0)
    del lines[i : j + 1]
open(path, "w").write("\n".join(lines + block) + "\n")
sys.exit(3)
PY
}

# A backend or worker started before the settings block was written mails through the
# developer's own SMTP server. The worker sends a run's mail and the backend a sign-in link.
check_mail_settings() {
    local pids probe again="Restart ./rh dev backend and ./rh dev worker, then run again"
    pids=$(lsof -nP -iTCP:"$DEV_BACKEND_PORT" -sTCP:LISTEN -t 2>/dev/null)
    [ -n "$(celery_worktree_pids)" ] || die "This checkout's worker is not running" "Start it: ./rh dev worker"
    # shellcheck disable=SC2046,SC2086
    started_after "$SCRIPT_DIR/apps/backend/.env" $pids $(celery_worktree_pids) \
        || die "The backend or worker started before apps/backend/.env last changed" "$again"
    probe="sc-probe-$(date +%s)@local.dev"
    curl -sf -o /dev/null -H 'Content-Type: application/json' -d "{\"email\": \"$probe\"}" "$BACKEND_URL/auth/magic-link"
    for _ in $(seq 1 30); do
        curl -sf "$MAIL_URL/messages?to=$probe" | grep -q '"subject"' && return 0
        sleep 1
    done
    die "The backend's mail doesn't reach the mail catcher" "$again"
}

# Whether every process started after the file last changed.
started_after() {
    python3 - "$@" <<'PY'
import subprocess, sys
from datetime import datetime
from pathlib import Path

changed = Path(sys.argv[1]).stat().st_mtime
for pid in sys.argv[2:]:
    out = subprocess.run(["ps", "-o", "lstart=", "-p", pid], capture_output=True, text=True, env={"LC_ALL": "C", "PATH": "/bin:/usr/bin"}).stdout.strip()
    # ps rounds down to the second.
    if out and datetime.strptime(out, "%a %b %d %H:%M:%S %Y").timestamp() + 1 < changed:
        sys.exit(1)
PY
}

scenarios_summary() {
    local report="$1" out="$2" only="$3"
    python3 - "$report" "$out" "$only" <<'PY'
import json, sys
from pathlib import Path

try:
    report = json.load(open(sys.argv[1]))
except (OSError, ValueError):
    sys.exit(f"No Playwright report at {sys.argv[1]}: see the Playwright output above")
out = Path(sys.argv[2])
rows = []
def walk(suite):
    for s in suite.get("suites", []):
        walk(s)
    for spec in suite.get("specs", []):
        sid = spec["title"].split(" ")[0]
        res = [r for t in spec.get("tests", []) for r in t.get("results", [])]
        status = res[-1]["status"] if res else "skipped"
        bugs = [a.get("description", "") for t in spec.get("tests", []) for a in t.get("annotations", []) if a.get("type") == "bug"]
        rows.append((sid, status, spec["title"], bugs))
for s in report.get("suites", []):
    walk(s)
auth = [r for r in rows if r[0] == "authenticate"]
rows = [r for r in rows if r[0] != "authenticate"]
if auth and auth[0][1] != "passed":
    print("\nQuick Start sign-in failed, so no scenario ran: is the frontend up?")
# The suite has no planned skips: a skipped scenario counts as failed.
bad = [r for r in rows if r[1] != "passed"]
print(f"\n{len(rows) - len(bad)} passed, {len(bad)} failed or skipped, of {len(rows)} scenarios")
for sid, status, title, bugs in bad:
    print(f"  {status.upper()} {title}")
    for bug in bugs:
        print(f"         known bug: {bug}")
    print(f"         outcome {out / (sid + '.json')}")
    print(f"         video   {out / sid / 'video.webm'}")
    print(f"         trace   npx playwright show-trace {out / sid / 'trace.zip'}")
# An id with no row was mistyped or belongs to the other tier.
missing = sorted(set(filter(None, sys.argv[3].split(","))) - {r[0] for r in rows})
if missing:
    print(f"  NOT RUN {', '.join(missing)}: no such scenario in this tier")
sys.exit(1 if bad or missing or not rows or (auth and auth[0][1] != "passed") else 0)
PY
}

run_scenarios() {
    local tier="core" only="" seed=false run="" from="fresh"
    while [ $# -gt 0 ]; do
        case "$1" in
            --tier) tier="$2"; shift 2 ;;
            --only) only="$2"; shift 2 ;;
            --seed) seed=true; shift ;;
            --run) run="$2"; shift 2 ;;
            --yes)
                # shellcheck disable=SC2034  # upgrade_start reads it
                UPGRADE_YES=true
                shift ;;
            --from) from="$2"; shift 2 ;;
            --install) install_check; return ;;
            -h|--help) scenarios_usage; return 0 ;;
            *) err "Unknown option: $1"; scenarios_usage; exit 1 ;;
        esac
    done
    case "$tier" in core|full|full-only) ;; *) die "--tier is core, full or full-only, not '$tier'" ;; esac
    case "$from" in fresh|upgrade) ;; *) die "--from is fresh or upgrade, not '$from'" ;; esac
    run="${run:-$tier-$(date +%Y%m%d-%H%M)}"

    export BACKEND_URL FRONTEND_URL STUB_URL MOCK_JUDGE_URL TRAVEL_URL MAIL_URL IDP_URL PG_CONTAINER SCENARIO_RUN SCENARIO_TIER
    BACKEND_URL=$(scenario_url "$DEV_BACKEND_PORT")
    FRONTEND_URL=$(scenario_url "$DEV_FRONTEND_PORT")
    STUB_URL=$(scenario_url "$SCENARIO_STUB_PORT")
    MOCK_JUDGE_URL=$(scenario_url "$SCENARIO_JUDGE_PORT")
    TRAVEL_URL=$(scenario_url "$SCENARIO_AGENT_PORT")
    MAIL_URL=$(scenario_url "$((SCENARIO_MAIL_PORT + 1))")
    IDP_URL=$(scenario_url "$SCENARIO_IDP_PORT")
    PG_CONTAINER="${RHESIS_DEV_PREFIX}-postgres"
    SCENARIO_RUN="$run"
    SCENARIO_TIER="$tier"

    head1 "Release scenarios: tier $tier, run $run"
    note "   backend $BACKEND_URL, frontend $FRONTEND_URL, postgres $PG_CONTAINER"
    [ "$from" = upgrade ] || curl -sf -o /dev/null "$BACKEND_URL/docs" \
        || die "The backend is not answering on $BACKEND_URL" "Start the stack: ./rh dev up, then ./rh dev backend, worker and frontend"
    curl -s -o /dev/null "$FRONTEND_URL" \
        || die "The frontend is not answering on $FRONTEND_URL" "Start it: ./rh dev frontend"
    [ -d "$SCRIPT_DIR/apps/frontend/node_modules/@playwright/test" ] \
        || die "Playwright is not installed" "Run: cd apps/frontend && npm ci"

    [ -f "$SCRIPT_DIR/apps/backend/.env" ] || die "No apps/backend/.env in this checkout" "Run: ./rh dev init"
    # Made here, where a failure stops the run: stack_settings would write its message to .env.
    licence_key public >/dev/null
    write_stack_settings
    case $? in
        0) ;;
        # --from upgrade starts its own backend and worker after this.
        3) [ "$from" = upgrade ] || die "Wrote the scenario settings to apps/backend/.env" "Restart ./rh dev backend and ./rh dev worker, then run again" ;;
        *) die "Could not write the scenario settings to apps/backend/.env" ;;
    esac

    mkdir -p "$SCENARIOS_LOGS"
    trap stop_helpers EXIT
    step "Starting the helpers"
    # JSF breaks on newer Pythons, so the mock judge pins 3.12.
    MOCK_JUDGE_PORT=$SCENARIO_JUDGE_PORT start_helper mock_judge "$SCENARIO_JUDGE_PORT" /v1/models "$SCENARIOS_DIR/servers" \
        uv run --no-project --python 3.12 --with jsf --with fastapi --with uvicorn --with faker python mock_judge.py
    MAIL_PORT=$SCENARIO_MAIL_PORT start_helper mail_catcher "$((SCENARIO_MAIL_PORT + 1))" /health "$SCENARIOS_DIR/servers" \
        uv run --no-project --python 3.12 --with aiosmtpd --with cryptography python mail_catcher.py
    IDP_PORT=$SCENARIO_IDP_PORT start_helper mock_idp "$SCENARIO_IDP_PORT" /health "$SCRIPT_DIR/apps/backend" \
        uv run python "$SCENARIOS_DIR/servers/mock_idp.py"
    STUB_PORT=$SCENARIO_STUB_PORT start_helper support_stub "$SCENARIO_STUB_PORT" /health "$SCRIPT_DIR/apps/backend" \
        uv run python "$SCENARIOS_DIR/servers/support_stub.py"

    # Runs X6's Python metric. One serves every checkout, so a running one is reused.
    docker build -q -t rhesis-code-runner:dev "$SCRIPT_DIR/apps/code-runner" >/dev/null 2>"$SCENARIOS_LOGS/code_runner-build.log" \
        || die "Could not build the code runner" "See $SCENARIOS_LOGS/code_runner-build.log"
    start_helper code_runner "$DEV_CODE_RUNNER_PORT" /health "$SCRIPT_DIR" ./rh dev code-runner

    # seed.py adds what previous.py didn't.
    [ "$from" = upgrade ] && { upgrade_start; seed=true; }
    # Before seeding, whose runs mail their owner.
    check_mail_settings
    if ! seed_is_current; then
        rm -f "$SCENARIOS_STATE"
        seed=true
    fi
    if $seed; then
        step "Seeding"
        seed_phase base
    fi
    RHESIS_API_KEY=$(seed_value tokens K1 token) RHESIS_BASE_URL=$BACKEND_URL RHESIS_PROJECT_ID="" RHESIS_ENVIRONMENT=production \
        CONNECTOR_ENDPOINT=scenario_echo PYTHONUNBUFFERED=1 \
        start_helper connector_app "" "" "$SCRIPT_DIR/sdk" uv run python "$SCENARIOS_DIR/servers/connector_app.py"
    wait_registered scenario_echo || die "The connector app did not register" "See $SCENARIOS_LOGS/connector_app.log"
    if [ "$tier" != core ]; then
        start_helper travel_agent "$SCENARIO_AGENT_PORT" /health "$SCENARIOS_DIR" \
            python3 servers/launch_agent.py "$SCENARIO_AGENT_PORT"
        wait_registered travel_agent_chat || die "The travel agent did not register" "See $SCENARIOS_LOGS/travel_agent.log"
    fi
    seed_phase links runs traffic

    step "Running Playwright"
    local args=(test -c "$SCENARIOS_DIR/playwright.config.ts")
    [ "$tier" = core ] && args+=(--grep-invert @full)
    [ "$tier" = full-only ] && args+=(--grep-invert @core)
    [ -n "$only" ] && args+=(--grep "\\b($(echo "$only" | tr ',' '|')) ")
    (cd "$SCRIPT_DIR/apps/frontend" && npx playwright install chromium >/dev/null 2>&1)
    # An earlier run of this name must not answer for this one.
    local out="$SCENARIOS_DIR/out/$run" rc=0 played=0
    rm -f "$out/_report.json"
    (cd "$SCRIPT_DIR/apps/frontend" && NODE_PATH="$SCRIPT_DIR/apps/frontend/node_modules" npx playwright "${args[@]}") || played=$?
    scenarios_summary "$out/_report.json" "$out" "$only" || rc=$?
    [ "$played" = 0 ] || [ "$rc" != 0 ] || { err "Playwright ended with an error ($played)"; rc=1; }
    [ -z "$UPGRADE_DATA_BROKEN" ] || { err "$UPGRADE_DATA_BROKEN"; rc=1; }
    note "Outcomes, videos and traces: $out"
    note "Helper logs: $SCENARIOS_LOGS"
    return $rc
}
