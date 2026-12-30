"""What a metric can return, and what comes back."""

import pytest


@pytest.mark.parametrize(
    "returned, score",
    [("True", 1.0), ("False", 0.0), ("0.4", 0.4), ("3", 3.0), ("{'score': True}", 1.0)],
)
def test_score(runner, returned, score):
    result = runner.run_one(f"def evaluate(output):\n    return {returned}")

    assert (result["status"], result["score"]) == ("ok", score)


def test_reason_details_and_printed_text(runner):
    result = runner.run_one(
        "from datetime import date\n"
        "def evaluate(output):\n"
        "    print('looking at', output)\n"
        "    return {'score': 1, 'reason': 'fine', 'details': {'day': date(2026, 1, 2)}}",
        output="hi",
    )

    assert result["status"] == "ok"
    assert result["reason"] == "fine"
    assert result["details"] == {"day": "2026-01-02"}
    assert result["stdout"] == "looking at hi\n"
    assert result["error"] is None
    assert result["duration_ms"] > 0


@pytest.mark.parametrize(
    "returned, message",
    [
        ("None", "must be a number"),
        ("'good'", "must be a number"),
        ("{'reason': 'x'}", "needs a 'score'"),
        ("{'score': 'high'}", "must be a number"),
        ("float('nan')", "must be a number"),
        ("{'score': 1, 'details': 'x'}", "details must be a dict"),
        ("{'score': 1, 'details': {'x': float('nan')}}", "not JSON compliant"),
        ("{'score': 1, 'details': {'x': 'y' * 20000}}", "details is over"),
    ],
)
def test_unusable_return_values_are_errors(runner, returned, message):
    result = runner.run_one(f"def evaluate(output):\n    return {returned}")

    assert result["status"] == "error"
    assert result["score"] is None
    assert message in result["error"]["message"]


def test_only_declared_parameters_are_passed(runner):
    unit = {"input": "q", "output": "a", "trace": {"trace_id": "t1"}, "expectations": None}

    for name, value in [("input", "q"), ("output", "a"), ("trace.trace_id", "t1")]:
        parameter = name.split(".")[0]
        code = f"def evaluate({parameter}):\n    return {name} == {value!r}"
        assert runner.run_one(code, **unit)["score"] == 1


def test_json_reads_as_attributes_and_keys(runner):
    trace = {"tool_calls": [{"name": "find", "arguments": {"id": 42}}], "metadata": None}
    code = (
        "def evaluate(trace):\n"
        "    call = trace.tool_calls[0]\n"
        "    assert trace.metadata is None\n"
        "    return call.name == call['name'] == 'find' and call.arguments.id == 42"
    )

    assert runner.run_one(code, trace=trace)["score"] == 1


def test_missing_field_is_named(runner):
    result = runner.run_one("def evaluate(trace):\n    return trace.contxt", trace={"context": []})

    assert result["error"]["type"] == "AttributeError"
    assert "contxt" in result["error"]["message"] and "context" in result["error"]["message"]


def test_unknown_parameter_is_an_error(runner):
    result = runner.run_one("def evaluate(output, context):\n    return 1")

    assert "context" in result["error"]["message"]


def test_error_points_at_the_users_line(runner):
    result = runner.run_one(
        "def helper(x):\n    return 1 / x\ndef evaluate(output):\n    return helper(0)"
    )

    assert result["error"]["type"] == "ZeroDivisionError"
    assert result["error"]["line"] == 2
    assert "return 1 / x" in result["error"]["traceback"]
    assert "main.py" not in result["error"]["traceback"]


def test_long_error_message_is_cut(runner):
    result = runner.run_one("def evaluate(output):\n    raise ValueError('x' * 1_000_000)")

    assert result["error"]["type"] == "ValueError"
    assert result["error"]["message"] == "x" * 4_000


def test_syntax_error_has_its_line(runner):
    result = runner.run_one("def evaluate(output):\n    return (")

    assert (result["error"]["type"], result["error"]["line"]) == ("SyntaxError", 2)


def test_results_keep_the_order_of_the_units(runner):
    results = runner.run(
        "def evaluate(output):\n    return int(output)", *[{"output": str(n)} for n in range(25)]
    )

    assert [r["score"] for r in results] == list(range(25))


def test_one_failing_unit_leaves_the_others_alone(runner):
    results = runner.run(
        "def evaluate(output):\n    return 1 / int(output)",
        *[{"output": n} for n in ("1", "0", "2")],
    )

    assert [r["status"] for r in results] == ["ok", "error", "ok"]


@pytest.mark.parametrize(
    "package",
    [
        "bs4",
        "dateutil.parser",
        "deepdiff",
        "fastjsonschema",
        "jmespath",
        "jsonpath_ng",
        "markdown_it",
        "sqlglot",
    ],
)
def test_bundled_packages_import(runner, package):
    result = runner.run_one(f"import {package}\ndef evaluate(output):\n    return True")

    assert result["status"] == "ok", result["error"]


@pytest.mark.parametrize(
    "body",
    [
        "not json",
        "[]",
        {"units": [{}]},
        {"code": "x", "units": []},
        {"code": "x", "units": [{}] * 26},
        {"code": "x", "units": ["hi"]},
        {"code": "x" * 20_001, "units": [{}]},
        "[" * 100_000,
    ],
)
def test_malformed_requests_are_refused(runner, body):
    status, answer = runner.post(body)

    assert status == 400
    assert answer["error"]


def test_large_unit(runner):
    result = runner.run_one("def evaluate(output):\n    return len(output)", output="x" * 3_000_000)

    assert result["score"] == 3_000_000
