"""Spans made by @endpoint and @observe say where their function is, and readers turn the
``code.*`` attributes into one "file:line function" string."""

import functools
import inspect
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from rhesis.telemetry.attributes import CodeAttributes, code_location

from rhesis.sdk.telemetry import code_location as code_location_module
from rhesis.sdk.telemetry.code_location import code_attributes

REPO_ROOT = Path(__file__).resolve().parents[3]


def issue_refund(order_id):
    return order_id


@pytest.fixture
def tracer():
    from rhesis.sdk.telemetry.tracer import Tracer

    with patch("rhesis.sdk.telemetry.tracer.get_tracer_provider"):
        return Tracer(api_key="key", project_id="project", environment="test", base_url="http://x")


def test_a_function_gets_its_file_line_and_name():
    attributes = code_attributes(issue_refund)

    assert attributes == {
        CodeAttributes.FUNCTION_NAME: "issue_refund",
        CodeAttributes.FILE_PATH: Path(__file__).resolve().relative_to(REPO_ROOT).as_posix(),
        CodeAttributes.LINE_NUMBER: inspect.getsourcelines(issue_refund)[1],
    }


def test_a_wrapped_function_names_the_function_it_wraps():
    @functools.wraps(issue_refund)
    def wrapper(*args, **kwargs):
        return issue_refund(*args, **kwargs)

    assert code_attributes(wrapper) == code_attributes(issue_refund)


def test_a_method_is_named_by_its_class():
    class Tools:
        def refund(self):
            return None

    name = code_attributes(Tools().refund)[CodeAttributes.FUNCTION_NAME]

    assert name.endswith("Tools.refund")


@pytest.mark.parametrize(
    "func", [len, None, functools.partial(issue_refund, 1)], ids=["builtin", "none", "partial"]
)
def test_what_has_no_source_gets_nothing(func):
    assert code_attributes(func) == {}


def test_a_file_outside_any_repo_is_shown_from_the_working_directory(tmp_path, monkeypatch):
    path = tmp_path / "agent.py"
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(code_location_module, "_repo_root", lambda _: None)

    assert code_location_module._shown_path(path) == "agent.py"


def test_it_is_read_once_per_function():
    def lookup(order_id):
        return order_id

    with patch.object(inspect, "getsourcelines", wraps=inspect.getsourcelines) as read:
        code_attributes(lookup)
        code_attributes(lookup)

    assert read.call_count == 1


def test_the_tracer_sets_them_on_the_span(tracer):
    span = MagicMock()
    tracer._setup_span_attributes(span, "issue_refund", (1,), {}, None, func=issue_refund)

    span.set_attributes.assert_called_once_with(code_attributes(issue_refund))


@pytest.mark.parametrize(
    "attributes, expected",
    [
        (
            {"code.file.path": "app/tools.py", "code.line.number": 41, "code.function.name": "f"},
            "app/tools.py:41 f",
        ),
        (
            {"code.filepath": "app/agent.py", "code.lineno": 88, "code.function": "h"},
            "app/agent.py:88 h",
        ),
        ({"code.file.path": "app/tools.py"}, "app/tools.py"),
        ({"code.function.name": "f", "code.line.number": 3}, "f"),
        ({"code.line.number": 3}, None),
        ({}, None),
    ],
    ids=["current", "older", "file only", "function only", "line only", "none"],
)
def test_code_location(attributes, expected):
    assert code_location(attributes) == expected
