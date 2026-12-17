"""Probes over the connector: routed by project:env like functions, answered like metrics."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from rhesis.backend.app.services.connector.manager import ConnectionManager
from rhesis.backend.app.services.connector.pending import PROBE
from rhesis.backend.app.services.connector.rpc_client import SDKRpcClient
from rhesis.backend.app.services.connector.schemas import (
    FunctionMetadata,
    ProbeMetadata,
    RegisterMessage,
    WebSocketConnectionContext,
)
from tests.backend.services.connector.test_routing import ENV, KEY, PROJECT, ScanningRedis

PROBE_REQUEST = {
    "request_id": "probe-run-1",
    "request_type": "execute_probe",
    "probe_name": "refunds",
    "phase": "before",
    "context": {"test_run_id": "r", "test_id": "t", "repeat_index": 0, "tag": "r:t:0"},
    "project_id": PROJECT,
    "environment": ENV,
    "timeout": 10,
}


@pytest.fixture
def redis(mock_redis):
    fake = ScanningRedis()
    fake.publish = AsyncMock()
    mock_redis.is_available = True
    mock_redis.client = fake
    return fake


async def _connect(manager, conn_id, functions=("handle",), probes=("refunds",)):
    manager._connections[conn_id] = AsyncMock()
    manager._contexts[conn_id] = WebSocketConnectionContext(
        connection_id=conn_id, user_id="user-1", organization_id="org-1"
    )
    manager._connection_projects[conn_id] = set()
    manager._ack_connections.add(conn_id)
    await manager._register_routes(
        conn_id,
        KEY,
        [FunctionMetadata(name=f, parameters={}, return_type="str") for f in functions],
        [],
        [ProbeMetadata(name=p) for p in probes],
    )


def test_register_frames_carry_probes():
    message = RegisterMessage(
        sdk_version="0.25.0",
        functions=[],
        probes=[{"name": "refunds", "partitioned": True, "description": "by tag"}],
    )
    assert message.probes[0].partitioned is True
    assert RegisterMessage(sdk_version="0.24.0", functions=[]).probes == []


@pytest.mark.asyncio
async def test_probes_are_served_apart_from_functions(redis):
    manager = ConnectionManager()
    await _connect(manager, "agent", functions=("handle",), probes=("refunds",))

    functions, _ = await manager.served_names(PROJECT, ENV)
    assert functions == {"handle"}
    assert await manager.served_probes(PROJECT, ENV) == {"refunds"}
    assert await manager.served_probes(PROJECT, "development") == set()


@pytest.mark.asyncio
async def test_probe_rpc_reaches_the_connection_with_the_probe(redis):
    manager = ConnectionManager()
    await _connect(manager, "agent")
    await _connect(manager, "other", functions=("other",), probes=())

    await manager._handle_rpc_request(dict(PROBE_REQUEST))

    sent = manager._connections["agent"].send_json.await_args.args[0]
    assert sent["type"] == "execute_probe"
    assert (sent["probe_run_id"], sent["probe_name"], sent["phase"]) == (
        "probe-run-1",
        "refunds",
        "before",
    )
    assert sent["context"]["tag"] == "r:t:0"
    manager._connections["other"].send_json.assert_not_awaited()
    assert "probe-run-1" in manager._pending[PROBE]


@pytest.mark.asyncio
async def test_probe_result_is_acked_and_handed_to_the_worker(redis):
    manager = ConnectionManager()
    await _connect(manager, "agent")
    await manager._handle_rpc_request(dict(PROBE_REQUEST))

    result = {
        "type": "probe_result",
        "probe_run_id": "probe-run-1",
        "status": "success",
        "state": {"a": 1},
        "duration_ms": 3.0,
    }
    ack = await manager.handle_message(connection_id="agent", message=result)
    await asyncio.sleep(0)

    assert ack["type"] == "result_ack" and ack["probe_run_id"] == "probe-run-1"
    channel, payload = redis.publish.await_args.args
    assert channel == "ws:rpc:response:probe-run-1"
    assert json.loads(payload)["state"] == {"a": 1}
    assert "probe-run-1" not in manager._pending[PROBE]


@pytest.mark.asyncio
async def test_a_probe_nobody_serves_answers_with_an_error(redis):
    manager = ConnectionManager()
    await _connect(manager, "agent", probes=())

    await manager._handle_rpc_request(dict(PROBE_REQUEST))

    channel, payload = redis.publish.await_args.args
    assert channel == "ws:rpc:response:probe-run-1"
    assert json.loads(payload)["error"] == "send_failed"
    manager._connections["agent"].send_json.assert_not_awaited()


@pytest.mark.asyncio
async def test_rpc_client_routes_by_the_probe_route():
    client = SDKRpcClient()
    client._send_and_await = AsyncMock(return_value={"status": "success"})

    await client.send_and_await_probe_result(
        PROJECT, "LOCAL", "probe-run-1", "refunds", "after", {"tag": "x"}, timeout=10
    )

    kwargs = client._send_and_await.await_args.kwargs
    assert kwargs["routing_key"] == f"ws:routing:{PROJECT}:local:probe:refunds"
    assert kwargs["kind"] == PROBE and kwargs["timeout"] == 10
    assert kwargs["request"]["request_type"] == "execute_probe"
    assert kwargs["request"]["phase"] == "after"
