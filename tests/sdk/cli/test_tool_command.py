"""`rhesis tool`: any MCP tool from a shell."""

import json

from rhesis.sdk.cli import main
from tests.sdk.cli.conftest import Reply


def _answer(result):
    return Reply(body={"jsonrpc": "2.0", "id": 1, "result": result})


def test_calls_a_tool_from_this_checkout(api, api_key, repo, capsys):
    api.route("POST", "/mcp/", _answer({"content": [{"type": "text", "text": '{"id": "m-1"}'}]}))

    assert main(["tool", "create_metric", "--args", '{"name": "Refunds"}']) == 0

    [call] = api.calls("POST", "/mcp/")
    assert call.json["method"] == "tools/call"
    assert call.json["params"] == {
        "name": "create_metric",
        "arguments": {"name": "Refunds"},
    }
    assert "text/event-stream" in call.headers["accept"]
    # The checkout and branch go as headers, so what the tool creates joins this branch's work.
    assert {k.lower() for k in call.headers} >= {"x-rhesis-checkout", "x-rhesis-branch"}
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
    tool = {"name": "run_agent", "description": "Run a test set.", "inputSchema": schema}
    api.route("POST", "/mcp/", _answer({"tools": [tool]}))

    assert main(["tool", "run_agent", "--describe"]) == 0

    [call] = api.calls("POST", "/mcp/")
    assert call.json["method"] == "tools/list"
    out = capsys.readouterr().out
    assert out.startswith("Run a test set.\n") and json.loads(out.split("\n", 1)[1]) == schema
    assert main(["tool", "no_such_tool", "--describe"]) == 1


def test_an_event_stream_is_read_as_utf8(api, api_key, repo, capsys):
    # text/event-stream carries no charset; read as Latin-1 an em dash came out as "â".
    tool = {
        "name": "create_metric",
        "description": "Rules — not judges — first. 21 €.",
        "inputSchema": {},
    }
    payload = {"jsonrpc": "2.0", "id": 1, "result": {"tools": [tool]}}
    stream = f"event: message\ndata: {json.dumps(payload, ensure_ascii=False)}\n\n".encode()
    api.route("POST", "/mcp/", Reply(raw=stream, headers={"Content-Type": "text/event-stream"}))

    assert main(["tool", "create_metric", "--describe"]) == 0

    assert capsys.readouterr().out.startswith("Rules — not judges — first. 21 €.\n")


def test_lists_tools_follows_next_cursor(api, api_key, repo, capsys):
    def handle(req):
        cursor = req.json["params"].get("cursor")
        if cursor is None:
            return _answer({"tools": [{"name": "c_tool"}], "nextCursor": "page-2"})
        if cursor == "page-2":
            return _answer({"tools": [{"name": "a_tool"}, {"name": "b_tool"}]})
        raise AssertionError(f"unexpected cursor: {cursor}")

    api.route("POST", "/mcp/", handle)

    assert main(["tool"]) == 0
    assert capsys.readouterr().out.split() == ["a_tool", "b_tool", "c_tool"]
    calls = api.calls("POST", "/mcp/")
    assert [c.json["params"] for c in calls] == [{}, {"cursor": "page-2"}]


def test_describe_follows_next_cursor(api, api_key, repo, capsys):
    schema = {"type": "object", "properties": {"id": {"type": "string"}}}
    second_tool = {"name": "second_page_tool", "description": "On page 2.", "inputSchema": schema}

    def handle(req):
        cursor = req.json["params"].get("cursor")
        if cursor is None:
            return _answer({"tools": [{"name": "first_page_tool"}], "nextCursor": "p2"})
        return _answer({"tools": [second_tool]})

    api.route("POST", "/mcp/", handle)

    assert main(["tool", "second_page_tool", "--describe"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("On page 2.\n") and json.loads(out.split("\n", 1)[1]) == schema


def test_lists_tools_stops_on_repeated_cursor(api, api_key, repo, capsys):
    api.route("POST", "/mcp/", _answer({"tools": [{"name": "only_tool"}], "nextCursor": "loop"}))

    assert main(["tool"]) == 0
    assert capsys.readouterr().out.split() == ["only_tool"]
    assert len(api.calls("POST", "/mcp/")) == 2


def test_an_event_stream_splits_lines_only_at_cr_and_lf(api, api_key, repo, capsys):
    # The server writes U+2028 and U+0085 unescaped inside JSON strings.
    text = "a\u2028b\u2029c\x85d"
    payload = {"jsonrpc": "2.0", "id": 1, "result": {"content": [{"type": "text", "text": text}]}}
    stream = f"data: {json.dumps(payload, ensure_ascii=False)}\r\n\r\n".encode()
    api.route("POST", "/mcp/", Reply(raw=stream, headers={"Content-Type": "text/event-stream"}))

    assert main(["tool", "get_metric"]) == 0
    assert capsys.readouterr().out == text + "\n"


def test_handles_null_and_malformed_error_and_result_fields(api, api_key, repo, capsys):
    # JSON-RPC response with error: null and a valid result should succeed.
    api.route(
        "POST",
        "/mcp/",
        Reply(
            body={
                "jsonrpc": "2.0",
                "id": 1,
                "error": None,
                "result": {"content": [{"type": "text", "text": "ok"}]},
            }
        ),
    )
    assert main(["tool", "get_metric"]) == 0
    assert capsys.readouterr().out.strip() == "ok"

    # Non-dict error payload should raise CliError (exit 1), not AttributeError.
    api.route("POST", "/mcp/", Reply(body={"jsonrpc": "2.0", "id": 1, "error": "server failed"}))
    assert main(["tool", "get_metric"]) == 1
    assert "server failed" in capsys.readouterr().err

    # Error dict with null message should fall back to default error message.
    api.route(
        "POST",
        "/mcp/",
        Reply(body={"jsonrpc": "2.0", "id": 1, "error": {"message": None}}),
    )
    assert main(["tool", "get_metric"]) == 1
    assert "The tool call failed." in capsys.readouterr().err

    # Null result payload should raise CliError (exit 1), not AttributeError/KeyError.
    api.route("POST", "/mcp/", _answer(None))
    assert main(["tool", "get_metric"]) == 1


def test_lists_tools_handles_null_tools_and_entries(api, api_key, repo, capsys):
    api.route("POST", "/mcp/", _answer({"tools": None}))
    assert main(["tool"]) == 0
    assert capsys.readouterr().out == ""

    api.route("POST", "/mcp/", _answer({"tools": [None, {"name": "a_tool"}]}))
    assert main(["tool"]) == 0
    assert capsys.readouterr().out.split() == ["a_tool"]


def test_lists_tools_ignores_non_string_names_and_cursors(api, api_key, repo, capsys):
    api.route(
        "POST",
        "/mcp/",
        _answer(
            {
                "tools": [
                    {"name": {}},
                    {"name": ["bad"]},
                    {"name": 123},
                    {"name": "a_tool"},
                ],
                "nextCursor": {"page": 2},
            }
        ),
    )
    assert main(["tool"]) == 0
    assert capsys.readouterr().out.split() == ["a_tool"]
    assert len(api.calls("POST", "/mcp/")) == 1


def test_describe_handles_null_description_and_schema(api, api_key, repo, capsys):
    tool = {"name": "run_agent", "description": None, "inputSchema": None}
    api.route("POST", "/mcp/", _answer({"tools": [tool]}))

    assert main(["tool", "run_agent", "--describe"]) == 0
    out = capsys.readouterr().out
    assert out == "\n{}\n"


def test_tool_call_handles_null_content_and_entries(api, api_key, repo, capsys):
    api.route("POST", "/mcp/", _answer({"content": None}))
    assert main(["tool", "get_metric"]) == 0
    assert capsys.readouterr().out == "\n"

    api.route(
        "POST",
        "/mcp/",
        _answer(
            {"content": [None, {"type": "text", "text": None}, {"type": "text", "text": "hi"}]}
        ),
    )
    assert main(["tool", "get_metric"]) == 0
    assert capsys.readouterr().out == "hi\n"
