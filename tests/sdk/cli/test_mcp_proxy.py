"""`rhesis mcp`: forwarding, SSE, refresh-and-retry and the signed-out answers."""

import io
import json
import os
import subprocess
import sys

from rhesis.sdk import credentials
from rhesis.sdk.cli.mcp_proxy import SIGN_IN_TOOL, McpProxy, iter_sse_messages
from tests.sdk.cli.conftest import Reply, add_oauth_routes, store_session

INIT = {
    "jsonrpc": "2.0",
    "id": 1,
    "method": "initialize",
    "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t"}},
}
INITIALIZED = {"jsonrpc": "2.0", "method": "notifications/initialized"}
LIST = {"jsonrpc": "2.0", "id": 2, "method": "tools/list"}
CALL = {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "x"}}


def run_proxy(*messages) -> list[dict]:
    stdin = io.StringIO("".join(json.dumps(m) + "\n" for m in messages) + "\n")
    stdout = io.StringIO()
    McpProxy(stdin, stdout).run()
    lines = stdout.getvalue().splitlines()
    return [json.loads(line) for line in lines]


def by_id(messages: list[dict]) -> dict:
    return {m.get("id"): m for m in messages}


def echo_server(api, sse: bool = False):
    def handle(request):
        body = request.json
        if "id" not in body:
            return Reply(202)
        if body["method"] == "initialize":
            result = {"protocolVersion": "2025-03-26", "capabilities": {"tools": {}}}
        else:
            result = {"echo": body["method"]}
        answer = {"jsonrpc": "2.0", "id": body["id"], "result": result}
        if sse:
            note = {"jsonrpc": "2.0", "method": "notifications/progress", "params": {}}
            raw = f"event: message\ndata: {json.dumps(note)}\n\ndata: {json.dumps(answer)}\n\n"
            return Reply(raw=raw.encode(), headers={"Content-Type": "text/event-stream"})
        return Reply(body=answer)

    api.route("POST", "/mcp/", handle)


def test_forwards_json_with_headers(api, api_key, repo):
    (repo / ".rhesis").mkdir()
    (repo / ".rhesis" / "settings.local.json").write_text(json.dumps({"project_id": "p-1"}))
    echo_server(api)
    out = by_id(run_proxy(INIT, INITIALIZED, LIST, CALL))
    assert out[1]["result"]["protocolVersion"] == "2025-03-26"
    assert out[2]["result"] == {"echo": "tools/list"}
    assert out[3]["result"] == {"echo": "tools/call"}
    assert len(out) == 3  # the notification gets no answer

    calls = api.calls("POST", "/mcp/")
    assert len(calls) == 4
    for call in calls:
        assert call.headers["authorization"] == f"Bearer {api_key}"
        assert call.headers["x-project-id"] == "p-1"
        assert call.headers["accept"] == "application/json, text/event-stream"
        assert call.headers["content-type"] == "application/json"
    assert "mcp-protocol-version" not in calls[0].headers
    assert all(c.headers["mcp-protocol-version"] == "2025-03-26" for c in calls[1:])


def test_start_session_gets_this_checkouts_id(api, api_key, repo):
    echo_server(api)
    start = {
        "jsonrpc": "2.0",
        "id": 4,
        "method": "tools/call",
        "params": {"name": "start_session", "arguments": {"request": "r", "repo": {"name": "a"}}},
    }
    run_proxy(INIT, start, start)
    calls = [c.json for c in api.calls("POST", "/mcp/") if c.json.get("id") == 4]
    ids = [c["params"]["arguments"]["repo"]["checkout_id"] for c in calls]
    # Made once and kept: both calls name the same checkout.
    assert len(ids) == 2 and ids[0] == ids[1] and len(ids[0]) == 8
    other = {**CALL, "params": {"name": "list_metrics", "arguments": {"repo": {"name": "a"}}}}
    run_proxy(other)
    assert "checkout_id" not in api.calls("POST", "/mcp/")[-1].json["params"]["arguments"]["repo"]


def test_sse_responses(api, api_key):
    echo_server(api, sse=True)
    out = run_proxy(LIST)
    assert out[0]["method"] == "notifications/progress"
    assert out[1] == {"jsonrpc": "2.0", "id": 2, "result": {"echo": "tools/list"}}


def test_sse_is_read_as_utf8(api, api_key):
    text = "Rules — not judges — first. 21 €."
    answer = {"jsonrpc": "2.0", "id": 2, "result": {"text": text}}
    raw = f"data: {json.dumps(answer, ensure_ascii=False)}\n\n".encode()
    api.route("POST", "/mcp/", Reply(raw=raw, headers={"Content-Type": "text/event-stream"}))
    assert run_proxy(LIST)[0]["result"]["text"] == text


def test_sse_parser_joins_multiline_data():
    lines = ['data: {"a":', "data: 1}", "", ": comment", 'data:{"b":2}']
    assert list(iter_sse_messages(lines)) == [{"a": 1}, {"b": 2}]


def test_401_refreshes_once_and_retries(api):
    add_oauth_routes(api)
    store_session(api.url, access="at-old")
    api.route(
        "POST",
        "/oauth/token",
        Reply(body={"access_token": "at-new", "expires_in": 900, "refresh_token": "rt-2"}),
    )

    def handle(request):
        if request.headers["authorization"] != "Bearer at-new":
            return Reply(401, {"detail": "expired"})
        return Reply(body={"jsonrpc": "2.0", "id": request.json["id"], "result": {"ok": True}})

    api.route("POST", "/mcp/", handle)
    out = run_proxy(LIST, CALL)
    assert by_id(out)[2]["result"] == {"ok": True}
    assert by_id(out)[3]["result"] == {"ok": True}
    assert len(api.calls("POST", "/oauth/token")) == 1
    assert credentials.get_entry(api.url)["access_token"] == "at-new"


def test_401_with_api_key_is_an_error(api, api_key):
    api.route("POST", "/mcp/", Reply(401, {"detail": "bad key"}))
    out = run_proxy(LIST)
    assert out[0]["id"] == 2
    assert "RHESIS_API_KEY" in out[0]["error"]["message"]


def test_signed_out_answers_locally(api):
    out = run_proxy(INIT, INITIALIZED, LIST, CALL, {"jsonrpc": "2.0", "id": 4, "method": "ping"})
    answers = by_id(out)
    assert len(out) == 4
    init = answers[1]["result"]
    assert init["protocolVersion"] == "2025-06-18"
    assert init["capabilities"] == {"tools": {}}
    assert init["serverInfo"]["name"] == "Rhesis"
    tools = answers[2]["result"]["tools"]
    assert [t["name"] for t in tools] == [SIGN_IN_TOOL]
    assert "rhesis login" in tools[0]["description"]
    call = answers[3]["result"]
    assert call["isError"] is True and "rhesis login" in call["content"][0]["text"]
    assert answers[4]["result"] == {}
    assert api.requests == []


def test_signing_in_needs_no_restart(api):
    api.route(
        "POST", "/mcp/", lambda r: Reply(body={"jsonrpc": "2.0", "id": r.json["id"], "result": 1})
    )
    assert run_proxy(LIST)[0]["result"]["tools"][0]["name"] == SIGN_IN_TOOL
    store_session(api.url)
    assert run_proxy(LIST)[0]["result"] == 1


def test_unreachable_instance(monkeypatch, api_key):
    monkeypatch.setenv("RHESIS_BASE_URL", "http://127.0.0.1:9")
    out = run_proxy(LIST)
    assert out[0]["id"] == 2 and "Could not reach Rhesis" in out[0]["error"]["message"]


def test_bad_json_line():
    stdin = io.StringIO("not json\n")
    stdout = io.StringIO()
    McpProxy(stdin, stdout).run()
    assert json.loads(stdout.getvalue())["error"]["code"] == -32700


def test_stdout_is_only_jsonrpc(api):
    """The real console entry point, signed out: every stdout line is a JSON-RPC message."""
    stdin = "".join(json.dumps(m) + "\n" for m in (INIT, INITIALIZED, LIST, CALL))
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys; from rhesis.sdk.cli import main; sys.exit(main())",
            "mcp",
        ],
        input=stdin,
        capture_output=True,
        text=True,
        env=dict(os.environ),
        timeout=60,
    )
    assert result.returncode == 0
    lines = result.stdout.splitlines()
    assert len(lines) == 3
    assert all(json.loads(line)["jsonrpc"] == "2.0" for line in lines)


def test_a_leftover_mcp_url_is_named_not_sent_to_cloud(monkeypatch, api_key):
    # The old plugin setup pointed at a self-hosted instance; going to cloud would fail quietly.
    monkeypatch.setenv("RHESIS_MCP_URL", "http://localhost:8080/mcp/")
    out = by_id(run_proxy(INIT, LIST, CALL))
    assert out[1]["result"]["serverInfo"]["name"] == "Rhesis"
    description = out[2]["result"]["tools"][0]["description"]
    assert "/rhesis-update" in description
    assert "rhesis init --local --url http://localhost:8080" in description
    assert out[3]["result"]["isError"] is True


def test_a_leftover_mcp_url_is_ignored_once_an_instance_is_chosen(api, api_key, monkeypatch):
    monkeypatch.setenv("RHESIS_MCP_URL", "http://localhost:8080/mcp/")
    echo_server(api)
    assert by_id(run_proxy(LIST))[2]["result"] == {"echo": "tools/list"}
