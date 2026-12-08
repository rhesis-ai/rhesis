"""`rhesis tool`: any MCP tool from a shell."""

import json

from rhesis.sdk.cli import main
from tests.sdk.cli.conftest import Reply


def _store_session(repo):
    (repo / ".rhesis").mkdir(exist_ok=True)
    (repo / ".rhesis" / "settings.local.json").write_text(json.dumps({"session_id": "s-1"}))


def _answer(result):
    return Reply(body={"jsonrpc": "2.0", "id": 1, "result": result})


def test_calls_a_tool_with_the_stored_session(api, api_key, repo, capsys):
    _store_session(repo)
    api.route("POST", "/mcp/", _answer({"content": [{"type": "text", "text": '{"id": "m-1"}'}]}))

    assert main(["tool", "create_metric", "--args", '{"name": "Refunds"}']) == 0

    [call] = api.calls("POST", "/mcp/")
    assert call.json["method"] == "tools/call"
    assert call.json["params"] == {
        "name": "create_metric",
        "arguments": {"name": "Refunds", "session_id": "s-1"},
    }
    assert "text/event-stream" in call.headers["accept"]
    assert capsys.readouterr().out.strip() == '{"id": "m-1"}'


def test_reads_an_event_stream_and_reports_a_tool_error(api, api_key, repo, capsys):
    payload = {
        "jsonrpc": "2.0",
        "id": 1,
        "result": {"isError": True, "content": [{"type": "text", "text": "Not found"}]},
    }
    stream = f"event: message\ndata: {json.dumps(payload)}\n\n".encode()
    api.route("POST", "/mcp/", Reply(raw=stream, headers={"Content-Type": "text/event-stream"}))

    assert main(["tool", "get_project", "--args", '{"project_id": "p"}']) == 1

    [call] = api.calls("POST", "/mcp/")
    assert "session_id" not in call.json["params"]["arguments"]
    assert capsys.readouterr().out.strip() == "Not found"


def test_lists_tools_and_refuses_bad_arguments(api, api_key, repo, capsys):
    api.route("POST", "/mcp/", _answer({"tools": [{"name": "b_tool"}, {"name": "a_tool"}]}))

    assert main(["tool"]) == 0
    assert capsys.readouterr().out.split() == ["a_tool", "b_tool"]
    assert main(["tool", "create_metric", "--args", "[1]"]) == 1


def test_describe_prints_the_description_and_input_schema(api, api_key, repo, capsys):
    schema = {"type": "object", "properties": {"plan": {"type": "object"}}}
    tool = {"name": "update_session", "description": "Change the plan.", "inputSchema": schema}
    api.route("POST", "/mcp/", _answer({"tools": [tool]}))

    assert main(["tool", "update_session", "--describe"]) == 0

    [call] = api.calls("POST", "/mcp/")
    assert call.json["method"] == "tools/list"
    out = capsys.readouterr().out
    assert out.startswith("Change the plan.\n") and json.loads(out.split("\n", 1)[1]) == schema
    assert main(["tool", "no_such_tool", "--describe"]) == 1
