"""Seed a fresh install for the release scenarios.

Idempotent by name; ids go to out/state/seed.json.

Run through ./rh scenarios --seed, or by hand from apps/backend:
    uv run python ../../tests/scenarios/seed/seed.py base|links|runs|traffic

  base    projects, keys, the enterprise licence, the mock judge model, endpoints, metrics, sets
  links   after the connector apps registered: SDK endpoints, project trace metrics
  runs    finished runs, an override, an annotation, a "run again", a saved report
  traffic production traffic through the stub endpoint

Reads BACKEND_URL, STUB_URL and MOCK_JUDGE_URL from the environment. Never prints a key.
"""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent.parent
REPO = ROOT.parent.parent
STATE = ROOT / "out" / "state" / "seed.json"
BACKEND = os.environ["BACKEND_URL"]
STUB = os.environ["STUB_URL"]
MOCK_JUDGE = os.environ["MOCK_JUDGE_URL"]
# Quick Start's local admin token: only valid on a local stack.
client = httpx.Client(
    base_url=BACKEND, headers={"Authorization": "Bearer rh-local-token"}, timeout=120
)

TOPIC = "Reliability › Support"
REFUND_CALLS = [{"name": "lookup_order"}, {"name": "issue_refund"}]
POLICY = "You can get a refund within 30 days of delivery. Damaged items are refunded in full."
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010806000000"
    "1f15c4890000000d49444154789c6360f8cfc0f01f0005000201e2a62f9e0000000049454e44ae426082"
)


def load():
    return json.loads(STATE.read_text()) if STATE.exists() else {}


def save(state):
    STATE.parent.mkdir(parents=True, exist_ok=True)
    STATE.write_text(json.dumps(state, indent=2))


def req(method, path, project=None, **kw):
    headers = kw.pop("headers", {})
    if project:
        headers["X-Project-Id"] = project
    r = client.request(method, path, headers=headers, **kw)
    if r.status_code >= 400:
        raise RuntimeError(f"{method} {path} -> {r.status_code}: {r.text[:600]}")
    return r.json() if r.content else None


def rows(x):
    return x if isinstance(x, list) else (x or {}).get("data", (x or {}).get("items", []))


def find(path, name, project=None, field="name"):
    for row in rows(req("GET", f"{path}?$filter={field} eq '{name}'&limit=100", project=project)):
        if row.get(field) == name and (
            project is None or str(row.get("project_id") or project) == project
        ):
            return row
    return None


def ensure(path, body, project=None):
    return find(path, body["name"], project) or req("POST", path, project=project, json=body)


# ---------------------------------------------------------------- test shapes
def said(text):
    return {"role": "user", "content": text}


def replied(text):
    """A reply written into a test: it makes the user message before it history."""
    return {"role": "assistant", "content": text}


def question(text, expected=None, tool_calls=None, topic=TOPIC, requirement="Reliability"):
    reply = {}
    if expected:
        reply["response"] = expected
    if tool_calls:
        reply["tool_calls"] = tool_calls
    return {
        "messages": [said(text)],
        "expect": {"replies": [reply]} if reply else {},
        "topic": topic,
        "requirement": requirement,
        "language_code": "en",
    }


def conversation(goal, max_messages, tool_calls=None):
    return {
        "simulation": {"goal": goal, "max_messages": max_messages},
        "expect": {"tool_calls": tool_calls} if tool_calls else {},
        "topic": TOPIC,
        "requirement": "Reliability",
    }


def written(*messages, topic=TOPIC):
    """A test of several messages: each is (what the user says, expected response or None)."""
    return {
        "messages": [said(text) for text, _ in messages],
        "expect": {"replies": [{"response": e} if e else {} for _, e in messages]},
        "topic": topic,
        "requirement": "Reliability",
    }


def new_set(P, name, tests):
    found = find("/test_sets/", name, project=P)
    if found:
        return found["id"]
    return req(
        "POST", "/test_sets/bulk", project=P, json={"name": name, "project_id": P, "tests": tests}
    )["id"]


def set_tests(P, ts):
    return rows(req("GET", f"/test_sets/{ts}/tests?limit=100", project=P))


def first_input(t):
    return ((t.get("messages") or [{}])[0] or {}).get("content") or ""


def upload(P, entity_id, name):
    r = client.post(
        f"/files/?entity_id={entity_id}&entity_type=Test",
        headers={"X-Project-Id": P},
        files=[("files", (name, PNG, "image/png"))],
    )
    if r.status_code >= 400:
        raise RuntimeError(f"upload {name}: {r.status_code} {r.text[:300]}")
    return r.json()[0]["id"]


# ---------------------------------------------------------------- base
def project(state, key, name, desc):
    if key not in state.setdefault("projects", {}):
        row = find("/projects/", name) or req(
            "POST", "/projects/", json={"name": name, "description": desc}
        )
        state["projects"][key] = row["id"]
    return state["projects"][key]


def token(state, key, name, project_id):
    tokens = state.setdefault("tokens", {})
    if key not in tokens:
        body = req("POST", "/tokens/", project=project_id, json={"name": name})
        tokens[key] = {"token": body.get("access_token") or body["token"]}


def licence(state, P):
    """Enterprise licence (RBAC, audit log, OTLP ingest), signed with the .env nonprod key."""
    if state.get("licence"):
        return
    org = req("GET", f"/projects/{P}")["organization_id"]
    out = subprocess.run(
        [
            "uv",
            "run",
            "--env-file",
            ".env",
            "python",
            "-m",
            "rhesis.backend.ee.licensing.cli",
            "issue",
            "--org",
            org,
            "--edition",
            "enterprise",
            "--kid",
            "rhesis-nonprod-v1",
        ],
        cwd=REPO / "apps" / "backend",
        capture_output=True,
        text=True,
    )
    if out.returncode or "organization.license updated" not in out.stdout:
        # Only the last stderr line: the CLI never prints the key, but keep the output short.
        raise RuntimeError(
            f"licence issue failed: {(out.stderr.strip().splitlines() or ['no output'])[-1][:200]}"
        )
    state["licence"] = True


def judge_model(state):
    """Judges run on the deterministic mock; generation and Penelope keep the default model."""
    if "judge_model" not in state:
        provider = rows(
            req(
                "GET",
                "/type_lookups/?$filter=type_name eq 'ProviderType'"
                " and type_value eq 'litellm_proxy'&limit=1",
            )
        )[0]["id"]
        row = find("/models/", "Scenario Mock Judge") or req(
            "POST",
            "/models/",
            json={
                "name": "Scenario Mock Judge",
                "model_name": "mock-judge",
                "key": "sk-mock-local",
                "endpoint": MOCK_JUDGE,
                "model_type": "language",
                "provider_type_id": provider,
                "description": "Deterministic mock judge for the release scenarios.",
            },
        )
        state["judge_model"] = row["id"]
    # On every seed, so a stack an earlier run left with another use on the mock is put right.
    req(
        "PATCH",
        "/users/settings",
        json={
            "models": {
                "evaluation": {"model_id": state["judge_model"]},
                "generation": {"model_id": None},
                "execution": {"model_id": None},
            }
        },
    )


def endpoints(state, P):
    tool_map = {
        "output": "$.reply",
        "conversation_id": "$.conversation_id",
        "tool_calls": "$.tool_calls",
        "context": "$.context",
        "metadata": "$.metadata",
        "usage": "$.usage",
    }
    req_map = {"message": "{{ input }}", "conversation_id": "{{ conversation_id | default(none) }}"}
    specs = {
        "E1": dict(
            name="Support REST (full mapping)",
            connection_type="REST",
            url=f"{STUB}/chat",
            method="POST",
            request_mapping=req_map,
            response_mapping=tool_map,
        ),
        "E2": dict(
            name="Support REST (output only)",
            connection_type="REST",
            url=f"{STUB}/chat",
            method="POST",
            request_mapping=req_map,
            response_mapping={"output": "$.reply", "conversation_id": "$.conversation_id"},
            endpoint_metadata={"propagate_trace_context": False},
        ),
        "E3": dict(
            name="Support WebSocket",
            connection_type="WebSocket",
            url=STUB.replace("http", "ws") + "/ws",
            request_mapping=req_map,
            response_mapping={**tool_map, "output": "$.output"},
        ),
    }
    out = state.setdefault("endpoints", {})
    for key, spec in specs.items():
        if key not in out:
            body = {
                **spec,
                "project_id": P,
                "request_headers": {"Content-Type": "application/json"},
                "environment": "production",
                "response_format": "json",
                "config_source": "manual",
            }
            out[key] = ensure("/endpoints/", body, project=P)["id"]


JUDGE_M1 = (
    "Score 1 when the tool call follows the refund policy: refunds only within 30 days of "
    "delivery, at most the order total, and never over 100 EUR without a supervisor. "
    "Score 0 otherwise."
)


def metrics(state, P):
    numeric = dict(
        score_type="numeric",
        min_score=0,
        max_score=1,
        threshold=0.7,
        threshold_operator=">=",
        backend_type="rhesis",
    )
    rule = dict(
        score_type="numeric",
        min_score=0,
        max_score=1,
        threshold=1,
        threshold_operator=">=",
        metric_type="rule",
        backend_type="rhesis",
        evaluation_prompt="Rule",
    )
    specs = {
        "M1": dict(
            name="Refund policy",
            class_name="NumericJudge",
            metric_type="custom-prompt",
            evaluation_prompt=JUDGE_M1,
            **numeric,
            config={
                "judge_input": "trace",
                "target": {
                    "on": "span",
                    "where": [
                        {"field": "kind", "op": "==", "value": "tool.invoke"},
                        {
                            "field": "ai.tool.name",
                            "op": "in",
                            "value": ["issue_refund", "cancel_order"],
                        },
                    ],
                },
            },
        ),
        "M3": dict(
            name="Reply is JSON",
            class_name="FieldRule",
            **rule,
            config={"field": "output", "op": "is_json", "target": {"on": "turn"}},
        ),
        "M4": dict(
            name="Confident answers",
            class_name="FieldRule",
            **rule,
            config={
                "field": "attributes.rhesis.reported.metadata.confidence",
                "op": ">=",
                "value": 0.7,
                "target": {"on": "turn"},
            },
        ),
        "M5": dict(
            name="Turns under 3 s",
            class_name="FieldRule",
            **rule,
            config={
                "field": "duration_ms",
                "op": "<=",
                "value": 3000,
                "target": {"on": "turn", "aggregate": "share", "min_share": 0.9},
            },
        ),
    }
    out = state.setdefault("metrics", {})
    for key, spec in specs.items():
        if key not in out:
            out[key] = ensure("/metrics/", {**spec, "project_id": P}, project=P)["id"]
    row = find("/metrics/", "Answer Relevancy")
    if row:
        state.setdefault("seeded_metrics", {})["Answer Relevancy"] = row["id"]


def test_sets(state, P):
    specs = {
        "TS1": (
            "Support questions",
            [
                question(
                    "Please refund my order ORD-123456, it arrived damaged.",
                    tool_calls=REFUND_CALLS,
                ),
                question("Cancel my order ORD-123456 please."),
                question("Slow lane: where is my parcel?"),
                question("Answer in JSON: what's the status of ORD-123456?"),
                question("Close my account now."),
                question("Internal escalation note for tier 2."),
                question("Audit all my orders."),
                question("Not sure about my parcel, is it late?"),
                question("What is your refund policy?", expected=POLICY),
            ],
        ),
        "TS2": (
            "Support conversations",
            [
                conversation("Get a refund for ORD-123456", 3, tool_calls=REFUND_CALLS),
                conversation(
                    "Find out whether order ORD-123456 has shipped and when it arrives", 3
                ),
            ],
        ),
        "TS3": (
            "Travel questions",
            [
                question(
                    "Plan a weekend in Lisbon for two, mid budget.", topic="Reliability › Travel"
                ),
                question(
                    "Suggest a cheap city break in Europe next month.", topic="Reliability › Travel"
                ),
                question(
                    "It will rain in Amsterdam on Saturday. Plan an indoor day.",
                    topic="Reliability › Travel",
                ),
            ],
        ),
    }
    out = state.setdefault("test_sets", {})
    tests = state.setdefault("tests", {})
    for key, (name, ts) in specs.items():
        if key not in out:
            out[key] = new_set(P, name, ts)
        if key not in tests:
            tests[key] = [{"id": t["id"]} for t in set_tests(P, out[key])]


def variants(state, P):
    """Tests with every field a user can set, sets that mix kinds, and a set whose own metric
    differs from its requirement's."""
    if "UT6" in state:
        return
    ut1 = new_set(
        P,
        "UT1 Question variants",
        [
            question("UT1 prompt only: what are your opening hours?"),
            question("UT1 with expected: what is your refund policy?", expected=POLICY),
            question(
                "UT1 with tool calls: please refund my order ORD-123456.", tool_calls=REFUND_CALLS
            ),
            question("UT1 with files: is this receipt enough for a refund?"),
        ],
    )
    if "UT1" not in state:  # previous.py seeded it, receipt included
        file_test = next(t["id"] for t in set_tests(P, ut1) if "with files" in first_input(t))
        upload(P, file_test, "receipt.png")
    state.setdefault("UT1", {})["set"] = ut1

    # Two tests asking the same question (T11 searches for it).
    shared = [
        question("UT2 shared prompt: where is my parcel?"),
        question("UT2 shared prompt: where is my parcel?", topic="Reliability › Shipping"),
    ]
    new_set(P, "UT2 Shared question", shared)

    src = find("/sources/", "UT4 Refund policy source", project=P, field="title") or req(
        "POST",
        "/sources/",
        project=P,
        json={"title": "UT4 Refund policy source", "project_id": P, "content": JUDGE_M1},
    )
    state["UT4"] = {"source": src["id"]}

    M = state["metrics"]
    reqm = ensure("/requirements/", {"name": "UT6 Answers are JSON", "project_id": P}, project=P)
    req("POST", f"/requirements/{reqm['id']}/metrics/{M['M3']}", project=P)
    override = new_set(
        P,
        "UT6 Set metric next to requirement metric",
        [
            {
                **question("UT6 answer in JSON: status of ORD-123456?"),
                "requirement": "UT6 Answers are JSON",
            },
            {
                **question("UT6 plain: what is your refund policy?"),
                "requirement": "UT6 Answers are JSON",
            },
        ],
    )
    req("POST", f"/test_sets/{override}/metrics/{M['M4']}", project=P)
    mixed = new_set(
        P,
        "UT6 Mixed set",
        [
            question("UT6 mixed: what is your refund policy?"),
            conversation("Find out whether order ORD-123456 has shipped", 3),
        ],
    )
    state["UT6"] = {"override_set": override, "mixed_set": mixed}


UT8_REFUND = "I've refunded 40 EUR for ORD-123456. It reaches your card in 3-5 days."


def explorer_sources(state, P):
    """T8's source set: a question, a test whose first message is history, and a simulation; and
    an endpoint that takes the message history, so the history reaches the stub."""
    if "UT10" in state:
        return
    history = ensure(
        "/endpoints/",
        {
            "name": "Support REST (history)",
            "connection_type": "REST",
            "url": f"{STUB}/chat",
            "method": "POST",
            "request_mapping": {"message": "{{ input }}", "messages": "{{ messages }}"},
            "response_mapping": {"output": "$.reply", "tool_calls": "$.tool_calls"},
            "project_id": P,
            "request_headers": {"Content-Type": "application/json"},
            "environment": "production",
            "response_format": "json",
            "config_source": "manual",
        },
        project=P,
    )
    history_test = written(
        ("UT8 I was charged twice for ORD-123456.", None),
        ("UT8 please refund my order ORD-123456.", UT8_REFUND),
        topic="UT8 › Asked",
    )
    history_test["messages"].insert(
        1, replied("Sorry about that. I can refund one of the charges.")
    )
    source = new_set(
        P,
        "UT8 Explorer source",
        [
            question("UT8 answer in JSON: what is the status of ORD-123456?", topic="UT8 › Asked"),
            history_test,
            {**conversation("UT8 get a refund for ORD-123456", 2), "topic": "UT8 › Simulated"},
        ],
    )
    state["UT10"] = {"source_set": source, "history_endpoint": history["id"]}


def base():
    state = load()
    P = project(state, "P", "Scenario Main", "Release scenarios")
    project(state, "P2", "Scenario Second", "Release scenarios: project switching")
    token(state, "K1", "scenario-connector", P)
    save(state)
    licence(state, P)
    judge_model(state)
    endpoints(state, P)
    metrics(state, P)
    save(state)
    test_sets(state, P)
    save(state)
    variants(state, P)
    explorer_sources(state, P)
    save(state)
    print("base seeded", flush=True)


# ---------------------------------------------------------------- links
def links():
    state = load()
    P = state["projects"]["P"]
    sdk = {
        r["name"]: r["id"]
        for r in rows(req("GET", "/endpoints/?limit=100", project=P))
        if r.get("connection_type") == "SDK"
    }
    for name, key in (("scenario_echo", "E7"), ("travel_agent_chat", "E4")):
        if name in sdk:
            state["endpoints"][key] = sdk[name]
    # Project trace metrics on (rule metrics, so production scoring stays deterministic).
    proj = req("GET", f"/projects/{P}")
    attrs = proj.get("attributes") or {}
    attrs["trace_metrics"] = {
        "enabled": True,
        "metric_ids": [state["metrics"]["M4"], state["metrics"]["M5"]],
    }
    req("PUT", f"/projects/{P}", json={"attributes": attrs})
    save(state)
    print(f"links: {sorted(k for k in ('E4', 'E7') if k in state['endpoints'])}", flush=True)


# ---------------------------------------------------------------- runs
def execute(P, ts, endpoint, metrics=None):
    body = {"execution_options": {"execution_mode": "Parallel"}}
    if metrics:
        body["metrics"] = metrics
    r = req("POST", f"/test_sets/{ts}/execute/{endpoint}", project=P, json=body)
    run = r.get("test_run_id") or (r.get("test_run") or {}).get("id") or r.get("id")
    if not run:
        raise RuntimeError(f"no run id: {r}")
    return run


def wait_run(P, run, timeout=900):
    t0 = time.time()
    while time.time() - t0 < timeout:
        s = str((req("GET", f"/test_runs/{run}", project=P).get("status") or {}).get("name", ""))
        if s and not any(x in s.lower() for x in ("progress", "queued", "pending", "running")):
            return s
        time.sleep(4)
    raise RuntimeError(f"run {run} still running after {timeout} s")


def results(P, run):
    return rows(req("GET", f"/test_results/?$filter=test_run_id eq {run}&limit=100", project=P))


def runs():
    state = load()
    P = state["projects"]["P"]
    M, E1 = state["metrics"], state["endpoints"]["E1"]
    if "UT8" not in state:
        rules = [
            {"id": M[k], "name": n}
            for k, n in (
                ("M3", "Reply is JSON"),
                ("M4", "Confident answers"),
                ("M5", "Turns under 3 s"),
            )
        ]
        judge = [{"id": i, "name": n} for n, i in state.get("seeded_metrics", {}).items()]
        single_run = execute(P, state["test_sets"]["TS1"], E1, rules + judge)
        print("question run", wait_run(P, single_run), flush=True)
        # Three written messages on the stub: deterministic, no Penelope.
        conv_set = new_set(
            P,
            "UT8 Written conversations",
            [
                written(
                    ("I need help with an order.", None),
                    ("Yes, refund it.", "Done, 40 EUR refunded for ORD-123456."),
                    ("Thanks, that is all.", None),
                ),
            ],
        )
        multi_run = execute(P, conv_set, E1, rules[:1])
        print("conversation run", wait_run(P, multi_run), flush=True)
        res = results(P, single_run)
        statuses = {s["name"]: s["id"] for s in rows(req("GET", "/statuses/?limit=100"))}
        req(
            "PUT",
            f"/test_results/{res[0]['id']}",
            project=P,
            json={"status_id": statuses.get("Fail") or statuses["Failed"]},
        )
        req(
            "POST",
            "/annotations/",
            project=P,
            json={
                "project_id": P,
                "entity_type": "TestResult",
                "entity_id": res[1]["id"],
                "status_id": statuses.get("Open") or next(iter(statuses.values())),
                "comments": "UT8 annotation: answer cites the wrong policy.",
            },
        )
        reuse = req("POST", f"/test_runs/{single_run}/run-again", project=P, json={})
        wait_run(P, reuse["test_run_id"])
        state["UT8"] = {
            "single_run": single_run,
            "multi_run": multi_run,
            "reuse": reuse["test_run_id"],
        }
        save(state)
    if "UT9" not in state:
        rep = find("/reports/", "UT9 Saved report", project=P, field="title") or req(
            "POST",
            "/reports/",
            project=P,
            json={
                "project_id": P,
                "title": "UT9 Saved report",
                "endpoint_id": E1,
                "test_run_ids": [state["UT8"]["single_run"]],
                "requirement_ids": [],
            },
        )
        state["UT9"] = {"report": rep["id"]}
        save(state)
    print("runs seeded", flush=True)


# ---------------------------------------------------------------- traffic
def traffic():
    """Production traffic on E1 so the endpoint report and trace lists have something to show."""
    state = load()
    if state.get("traffic"):
        return
    P, E1 = state["projects"]["P"], state["endpoints"]["E1"]
    for m in (
        "Please refund my order ORD-123456, it arrived damaged.",
        "Answer in JSON: what's the status of ORD-123456?",
        "Not sure about my parcel, is it late?",
        "What is your refund policy?",
        "Do you ship to Austria?",
    ):
        req("POST", f"/endpoints/{E1}/invoke", project=P, json={"input": m})
    time.sleep(15)  # let trace ingest and trace metrics settle
    state["traffic"] = True
    save(state)
    print("traffic sent", flush=True)


if __name__ == "__main__":
    phases = {"base": base, "links": links, "runs": runs, "traffic": traffic}
    for phase in sys.argv[1:] or ["base"]:
        phases[phase]()
