"""Seed the last release through its API (seed); check its data after the upgrade (check).

./rh scenarios --from upgrade runs them, with localize after the upgrade; seed.py then adds
what the release can't express. The release runs in containers, so its URLs for the stub and the
mock judge go through host.docker.internal. Never prints a key.
"""

import json
import os
import sys

import seed
from seed import MOCK_JUDGE, POLICY, REFUND_CALLS, STUB, find, load, req, rows, save, set_tests


def in_docker(url):
    return url.replace("localhost", "host.docker.internal").replace(
        "127.0.0.1", "host.docker.internal"
    )


def old_shape(test):
    """A test as the release took it: a question is a prompt, a conversation a goal."""
    category, topic = test["topic"].split(" › ")
    old = {"requirement": test["requirement"], "category": category, "topic": topic}
    if "simulation" in test:
        config = {"goal": test["expect"]["goal"], "max_turns": test["simulation"]["max_turns"]}
        if "tool_calls" in test["expect"]:
            config["expected_tool_calls"] = test["expect"]["tool_calls"]
        return {**old, "test_type": "Multi-Turn", "test_configuration": config}
    turn = test["turns"][0]
    prompt = {"content": turn["input"], "language_code": "en"}
    if "response" in turn["expect"]:
        prompt["expected_response"] = turn["expect"]["response"]
    if "tool_calls" in turn["expect"]:
        old["test_configuration"] = {"expected_tool_calls": turn["expect"]["tool_calls"]}
    return {**old, "prompt": prompt, "test_type": "Single-Turn"}


def takes_old_shape():
    """Releases before tests became turns take a prompt or a goal per test."""
    schemas = req("GET", "/openapi.json")["components"]["schemas"]
    return "prompt" in schemas.get("TestData", {}).get("properties", {})


def fact(test):
    """What a test asks and expects, read the same from what seed.py sends and the API returns."""
    turn = (test.get("turns") or [{}])[0]
    expect = turn.get("expect") or test.get("expect") or {}
    calls = [c["name"] for c in expect.get("tool_calls") or []]
    max_turns = (test.get("simulation") or {}).get("max_turns")
    return json.dumps(
        [turn.get("input") or expect.get("goal"), expect.get("response"), calls, max_turns]
    )


SENT = {}  # set id -> the facts of the tests sent to it


def recording(new_set):
    def wrapped(P, name, tests):
        ts = new_set(P, name, tests)
        SENT[ts] = sorted(fact(t) for t in tests)
        return ts

    return wrapped


def old_new_set(P, name, tests):
    found = find("/test_sets/", name, project=P)
    if found:
        return found["id"]
    old = [old_shape(t) for t in tests]
    body = {"name": name, "project_id": P, "test_set_type": old[0]["test_type"], "tests": old}
    return req("POST", "/test_sets/bulk", project=P, json=body)["id"]


def variants(state, P):
    ut1 = seed.new_set(
        P,
        "UT1 Question variants",
        [
            seed.question("UT1 prompt only: what are your opening hours?"),
            seed.question("UT1 with expected: what is your refund policy?", expected=POLICY),
            seed.question(
                "UT1 with tool calls: please refund my order ORD-123456.", tool_calls=REFUND_CALLS
            ),
            seed.question("UT1 with files: is this receipt enough for a refund?"),
        ],
    )
    file_test = next(
        t["id"]
        for t in set_tests(P, ut1)
        if "with files" in (seed.first_input(t) or (t.get("prompt") or {}).get("content") or "")
    )
    seed.upload(P, file_test, "receipt.png")
    state["UT1"] = {"set": ut1, "file_test": file_test}
    seed.new_set(
        P,
        "UT2 Shared question",
        [
            seed.question("UT2 shared prompt: where is my parcel?"),
            seed.question("UT2 shared prompt: where is my parcel?", topic="Reliability › Shipping"),
        ],
    )


def verdict_of(result):
    """The result's status and each metric's pass and score, as the release stored them."""
    metrics = ((result.get("test_metrics") or {}).get("metrics")) or {}
    return [
        result.get("status_id"),
        sorted([n, m.get("is_successful"), m.get("score")] for n, m in metrics.items()),
    ]


def release_run(state, P):
    """A finished run with a judge verdict, an override, an annotation and a report on it."""
    judge = [{"id": i, "name": n} for n, i in state.get("seeded_metrics", {}).items()]
    run = seed.execute(P, state["test_sets"]["TS1"], state["endpoints"]["E1"], judge or None)
    print("release run", seed.wait_run(P, run), flush=True)
    res = seed.results(P, run)
    statuses = {s["name"]: s["id"] for s in rows(req("GET", "/statuses/?limit=100"))}
    fail = statuses.get("Fail") or statuses["Failed"]
    req("PUT", f"/test_results/{res[0]['id']}", project=P, json={"status_id": fail})
    note = req(
        "POST",
        "/annotations/",
        project=P,
        json={
            "project_id": P,
            "entity_type": "TestResult",
            "entity_id": res[1]["id"],
            "status_id": statuses.get("Open") or next(iter(statuses.values())),
            "comments": "Release annotation: answer cites the wrong policy.",
        },
    )
    report = req(
        "POST",
        "/reports/",
        project=P,
        json={
            "project_id": P,
            "title": "Release report",
            "endpoint_id": state["endpoints"]["E1"],
            "test_run_ids": [run],
            "requirement_ids": [],
        },
    )
    verdicts = {r["id"]: verdict_of(r) for r in seed.results(P, run)}
    state["release"] = {
        "run": run,
        "verdicts": verdicts,
        "annotation": note["id"],
        "report": report["id"],
    }


def release_conversation(state, P):
    """A conversation run with a reviewer's verdict on its first turn (full tier: Penelope
    needs the real model)."""
    # Its own set: the release caches the judge's reading of each goal on the test, and R2
    # needs TS2 read by this checkout.
    goal = seed.conversation("Get a refund for ORD-123456", 3, tool_calls=seed.REFUND_CALLS)
    ts = seed.new_set(P, "Release conversation", [goal])
    run = seed.execute(P, ts, state["endpoints"]["E1"])
    print("release conversation run", seed.wait_run(P, run), flush=True)
    res = next(r for r in seed.results(P, run) if r.get("test_output"))
    statuses = {s["name"]: s["id"] for s in rows(req("GET", "/statuses/?limit=100"))}
    fail = statuses.get("Fail") or statuses["Failed"]
    note = req(
        "POST",
        "/annotations/",
        project=P,
        json={
            "project_id": P,
            "entity_type": "TestResult",
            "entity_id": res["id"],
            "status_id": fail,
            "target": {"type": "turn", "reference": "Turn 1"},
            "comments": "Release annotation: the first reply ignores the order number.",
        },
    )
    # The Fail turn annotation sets the result's status.
    annotated = req("GET", f"/test_results/{res['id']}", project=P)
    state["release"]["conversation"] = {
        "run": run,
        "result": res["id"],
        "status": annotated.get("status_id"),
        "annotation": note["id"],
    }


# What the release stored on an Explorer test besides its input; the upgrade clears them.
EXPLORER_RESULT_KEYS = {"output", "label", "labeler", "model_score", "metrics", "evaluation"}


def release_explorer(state, P):
    """An Explorer session as the release keeps it: outputs from the endpoint, a metric's labels,
    a person's label (an annotation) and topic markers."""
    session = req("POST", "/explorer/", project=P, json={"name": "Release explorer session"})["id"]
    metric = "Answer Relevancy" if "Answer Relevancy" in state.get("seeded_metrics", {}) else None
    settings = {"default_endpoint_id": state["endpoints"]["E1"]}
    if metric:
        settings["metric_ids"] = [state["seeded_metrics"][metric]]
    req("PUT", f"/explorer/{session}/settings", project=P, json=settings)
    asks = {
        "Release explorer: what is your refund policy?": "Release › Refunds",
        "Release explorer: not sure about my parcel, is it late?": "Release › Shipping",
    }
    tests = {
        text: req(
            "POST", f"/explorer/{session}/tests", project=P, json={"topic": topic, "input": text}
        )["id"]
        for text, topic in asks.items()
    }
    req("POST", f"/explorer/{session}/generate_outputs", project=P, json={})
    if metric:
        req("POST", f"/explorer/{session}/evaluate", project=P, json={"metric_names": [metric]})
    labelled = next(iter(tests.values()))
    req("PUT", f"/explorer/{session}/tests/{labelled}", project=P, json={"label": "fail"})
    state["release"]["explorer"] = {"session": session, "tests": tests, "labelled": labelled}


def seed_release():
    state = load()
    P = seed.project(state, "P", "Scenario Main", "Release scenarios")
    seed.project(state, "P2", "Scenario Second", "Release scenarios: project switching")
    seed.token(state, "K1", "scenario-connector", P)
    seed.MOCK_JUDGE, seed.STUB = in_docker(MOCK_JUDGE), in_docker(STUB)
    seed.judge_model(state)
    seed.endpoints(state, P)
    row = find("/metrics/", "Answer Relevancy")
    if row:
        state.setdefault("seeded_metrics", {})["Answer Relevancy"] = row["id"]
    seed.new_set = recording(old_new_set if takes_old_shape() else seed.new_set)
    seed.test_sets(state, P)
    variants(state, P)
    save(state)
    release_run(state, P)
    release_explorer(state, P)
    if os.environ.get("SCENARIO_TIER", "core") != "core":
        release_conversation(state, P)
    state["release"]["sets"] = SENT
    save(state)
    print("release seeded", flush=True)


def localize():
    """Point the endpoints and the judge back at the helpers on localhost."""
    state = load()
    P = state["projects"]["P"]
    for key in ("E1", "E2", "E3"):
        url = req("GET", f"/endpoints/{state['endpoints'][key]}", project=P)["url"]
        local = url.replace("host.docker.internal", "localhost")
        req("PUT", f"/endpoints/{state['endpoints'][key]}", project=P, json={"url": local})
    req("PUT", f"/models/{state['judge_model']}", json={"endpoint": MOCK_JUDGE})


def one_shape(output):
    return isinstance(output.get("turns"), list) and bool(output.get("stop_reason"))


def output_problems(P, results):
    """Every result's output in the one shape: its turns and why it stopped."""
    return [
        f"result {r['id']}: test_output has no turns and stop reason"
        for r in results
        if r.get("test_output") is not None and not one_shape(r["test_output"])
    ]


def conversation_problems(P, conversation):
    """The conversation's turns, its status and the turn annotation, read back."""
    if not conversation:
        return []
    result = req("GET", f"/test_results/{conversation['result']}", project=P)
    output = result.get("test_output") or {}
    problems = output_problems(P, [result])
    if not output.get("turns"):
        problems.append(f"conversation {result['id']} lost its turns")
    if result.get("status_id") != conversation["status"]:
        problems.append(f"conversation {result['id']} changed status")
    status = (result.get("status") or {}).get("name")
    if status not in ("Fail", "Failed") and result.get("verdict") != "fail":
        problems.append(f"conversation {result['id']} lost its Fail turn verdict")
    note = req("GET", f"/annotations/{conversation['annotation']}", project=P)
    target = (note.get("target_type"), note.get("target_reference"))
    if target != ("turn", "Turn 1"):
        problems.append(f"annotation {note['id']} lost its turn: {target}")
    return problems


def explorer_tree(P, session):
    nodes = req("GET", f"/explorer/{session}/tree", project=P)
    markers = [n for n in nodes if n["is_topic_marker"]]
    return [n for n in nodes if not n["is_topic_marker"]], markers


def explorer_problems(state, P, explorer):
    """The release's session reads back as whole tests with no stored result; Run fills them."""
    if not explorer:
        return []
    session, problems = explorer["session"], []
    tests, markers = explorer_tree(P, session)
    asks = sorted(((n.get("spec") or {}).get("turns") or [{}])[0].get("input") for n in tests)
    if asks != sorted(explorer["tests"]):
        problems.append(f"explorer session {session} reads {asks}")
    if any(n.get("result") for n in tests):
        problems.append(f"explorer session {session} shows a result before any run")
    if not markers:
        problems.append(f"explorer session {session} lost its topic markers")
    for test_id in explorer["tests"].values():
        kept = EXPLORER_RESULT_KEYS & set(
            req("GET", f"/tests/{test_id}", project=P).get("test_metadata") or {}
        )
        if kept:
            problems.append(f"explorer test {test_id} kept {sorted(kept)}")
    labels = req("GET", f"/annotations/entity/Test/{explorer['labelled']}", project=P)
    if not labels:
        problems.append(f"explorer test {explorer['labelled']} lost the person's label")
    run = seed.execute(P, session, state["endpoints"]["E1"])
    print("explorer run", seed.wait_run(P, run), flush=True)
    unfilled = [n["id"] for n in explorer_tree(P, session)[0] if not n.get("result")]
    if unfilled:
        problems.append(f"explorer run left {unfilled} without a result")
    return problems


def check():
    state = load()
    P, rel = state["projects"]["P"], state["release"]
    problems = []
    for ts, sent in rel["sets"].items():
        got = sorted(fact(t) for t in set_tests(P, ts))
        for f in sorted(set(sent) ^ set(got)):
            side = "lost" if f in sent else "gained"
            problems.append(f"set {ts} {side} a test: {f}")
    run = req("GET", f"/test_runs/{rel['run']}", project=P)
    if not run.get("status"):
        problems.append(f"run {rel['run']} has no status")
    results = {r["id"]: verdict_of(r) for r in seed.results(P, rel["run"])}
    for rid, verdict in rel["verdicts"].items():
        if not verdict[0] or not verdict[1] or results.get(rid) != verdict:
            problems.append(f"result {rid}: {results.get(rid)}, the release said {verdict}")
    problems += output_problems(P, seed.results(P, rel["run"]))
    problems += conversation_problems(P, rel.get("conversation"))
    problems += explorer_problems(state, P, rel.get("explorer"))
    file_test = req("GET", f"/tests/{state['UT1']['file_test']}", project=P)
    if not file_test["turns"][0].get("files"):
        problems.append(f"UT1: test {file_test['id']} lost its file")
    req("GET", f"/annotations/{rel['annotation']}", project=P)
    req("GET", f"/reports/{rel['report']}", project=P)
    if problems:
        sys.exit("The release's data did not read back whole:\n  " + "\n  ".join(problems))
    print(
        f"release data checked: {len(rel['sets'])} sets, run with {len(results)} results",
        flush=True,
    )


if __name__ == "__main__":
    {"seed": seed_release, "localize": localize, "check": check}[sys.argv[1]]()
