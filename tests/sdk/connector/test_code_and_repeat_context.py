"""The connector reports its code state, and tests know their repeat."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from rhesis.telemetry.constants import TestExecutionContext as TestContextConstants

from rhesis.sdk import current_test
from rhesis.sdk.connector import manager as manager_module
from rhesis.sdk.connector.executor import TestExecutor
from rhesis.sdk.connector.manager import ConnectorManager
from rhesis.sdk.telemetry.tracer import Tracer

CODE = {"repo_root_name": "agent", "git_sha": "abc", "dirty": False, "error": None}
FIELDS = TestContextConstants.Fields


@pytest.fixture
def manager(monkeypatch):
    monkeypatch.setattr(manager_module, "read_code_state", lambda: dict(CODE))
    mgr = ConnectorManager(
        api_key="k", project_id="p", environment="local", base_url="http://localhost:8080"
    )
    mgr._connection = AsyncMock()
    return mgr


@pytest.mark.asyncio
async def test_register_carries_code(manager):
    manager._registry.register("handle", lambda x: x, {})
    await manager._send_registration()
    assert manager._connection.send.call_args[0][0]["code"] == CODE


@pytest.mark.asyncio
async def test_test_result_carries_code(manager):
    manager._registry.register("handle", lambda x: x, {})
    await manager._handle_test_request(
        {"type": "execute_test", "test_run_id": "t1", "function_name": "handle", "inputs": {"x": 1}}
    )
    sent = manager._connection.send.call_args[0][0]
    assert sent["status"] == "success"
    assert sent["code"] == CODE


@pytest.mark.asyncio
async def test_code_state_failure_never_blocks_a_result(manager, monkeypatch):
    def boom():
        raise RuntimeError("git exploded")

    monkeypatch.setattr(manager_module, "read_code_state", boom)
    manager._registry.register("handle", lambda x: x, {})
    await manager._send_registration()
    sent = manager._connection.send.call_args[0][0]
    assert "git exploded" in sent["code"]["error"]


def _context(repeat=2):
    return {
        FIELDS.TEST_RUN_ID: "run-1",
        FIELDS.TEST_ID: "test-1",
        FIELDS.TEST_CONFIGURATION_ID: "cfg-1",
        FIELDS.REPEAT_INDEX: repeat,
    }


def test_current_test_outside_a_test():
    assert current_test() is None


@pytest.mark.asyncio
@pytest.mark.parametrize("disable_tracing", [False, True])
async def test_current_test_inside_a_test(disable_tracing):
    seen = {}

    def handle(x: int) -> int:
        seen["test"] = current_test()
        return x

    inputs = {"x": 1, TestContextConstants.CONTEXT_KEY: _context()}
    if disable_tracing:
        inputs["_rhesis_disable_tracing"] = True
    result = await TestExecutor().execute(handle, "handle", inputs)

    assert result["status"] == "success"
    test = seen["test"]
    assert (test.test_run_id, test.test_id, test.repeat_index) == ("run-1", "test-1", 2)
    assert test.tag == "run-1:test-1:2"
    assert current_test() is None


def test_span_gets_repeat_attribute():
    span = MagicMock()
    Tracer._set_test_context_attributes(MagicMock(), span, _context(repeat=3))
    span.set_attribute.assert_any_call("rhesis.test.repeat", 3)


def test_span_repeat_defaults_to_zero():
    context = _context()
    del context[FIELDS.REPEAT_INDEX]
    span = MagicMock()
    Tracer._set_test_context_attributes(MagicMock(), span, context)
    span.set_attribute.assert_any_call("rhesis.test.repeat", 0)
