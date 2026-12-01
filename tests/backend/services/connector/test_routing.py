"""Several SDK connections in one project and environment each keep their functions."""

import asyncio
import logging
from unittest.mock import AsyncMock

import pytest

from rhesis.backend.app.services.connector.manager import ConnectionManager
from rhesis.backend.app.services.connector.routes import (
    RouteKind,
    name_route,
    redis_route_key,
)
from rhesis.backend.app.services.connector.schemas import (
    FunctionMetadata,
    MetricMetadata,
    WebSocketConnectionContext,
)
from tests.backend.services.connector.test_reconnect import FakeRedis

PROJECT = "project-1"
ENV = "production"
KEY = f"{PROJECT}:{ENV}"


def _fn_key(name):
    return redis_route_key(name_route(KEY, RouteKind.FUNCTION, name))


class ScanningRedis(FakeRedis):
    async def scan_iter(self, match, count=None):
        prefix = match.rstrip("*")
        for key in list(self.values):
            if key.startswith(prefix):
                yield key


@pytest.fixture
def redis(mock_redis):
    fake = ScanningRedis()
    mock_redis.is_available = True
    mock_redis.client = fake
    return fake


async def _connect(manager, conn_id, functions, metrics=()):
    manager._connections[conn_id] = AsyncMock()
    manager._contexts[conn_id] = WebSocketConnectionContext(
        connection_id=conn_id, user_id="user-1", organization_id="org-1"
    )
    manager._connection_projects[conn_id] = set()
    await manager._register_routes(
        conn_id,
        KEY,
        [FunctionMetadata(name=f, parameters={}, return_type="str") for f in functions],
        [MetricMetadata(name=m) for m in metrics],
    )


async def _drop(manager, conn_id):
    manager.disconnect_by_connection_id(conn_id)
    await asyncio.sleep(0)  # let the Redis cleanup run


async def _invoke(manager, function_name, run_id):
    return await manager.send_test_request(PROJECT, ENV, run_id, function_name, {})


def _sent_to(manager, conn_id):
    return [
        c.args[0]["function_name"] for c in manager._connections[conn_id].send_json.await_args_list
    ]


@pytest.mark.asyncio
async def test_two_apps_in_one_project_each_get_their_calls():
    manager = ConnectionManager()
    await _connect(manager, "travel", ["travel_chat"])
    await _connect(manager, "research", ["research_chat"])

    assert await _invoke(manager, "travel_chat", "run-1")
    assert await _invoke(manager, "research_chat", "run-2")
    assert _sent_to(manager, "travel") == ["travel_chat"]
    assert _sent_to(manager, "research") == ["research_chat"]


@pytest.mark.asyncio
async def test_one_app_leaving_keeps_the_other_reachable():
    manager = ConnectionManager()
    await _connect(manager, "travel", ["travel_chat"])
    await _connect(manager, "short-lived", ["probe"])

    await _drop(manager, "short-lived")

    assert await _invoke(manager, "travel_chat", "run-1")
    assert not await _invoke(manager, "probe", "run-2")
    assert await manager.is_connected(PROJECT, ENV)
    assert manager.has_local_route(PROJECT, ENV, "travel_chat")
    assert not manager.has_local_route(PROJECT, ENV, "probe")


@pytest.mark.asyncio
async def test_a_replica_takes_over_when_the_newest_leaves():
    manager = ConnectionManager()
    await _connect(manager, "replica-a", ["chat"])
    await _connect(manager, "replica-b", ["chat"])

    assert await _invoke(manager, "chat", "run-1")
    assert _sent_to(manager, "replica-b") == ["chat"]

    await _drop(manager, "replica-b")

    assert await _invoke(manager, "chat", "run-2")
    assert _sent_to(manager, "replica-a") == ["chat"]


@pytest.mark.asyncio
async def test_same_name_from_another_app_wins_with_a_warning(caplog):
    manager = ConnectionManager()
    await _connect(manager, "app-a", ["chat", "search"])
    with caplog.at_level(logging.WARNING):
        await _connect(manager, "app-b", ["chat"])

    assert "Function 'chat'" in caplog.text
    assert await _invoke(manager, "chat", "run-1")
    assert _sent_to(manager, "app-b") == ["chat"]

    await _drop(manager, "app-b")
    assert await _invoke(manager, "chat", "run-2")
    assert _sent_to(manager, "app-a") == ["chat"]


@pytest.mark.asyncio
async def test_replicas_do_not_warn(caplog):
    manager = ConnectionManager()
    await _connect(manager, "replica-a", ["chat"])
    with caplog.at_level(logging.WARNING):
        await _connect(manager, "replica-b", ["chat"])
    assert "Function 'chat'" not in caplog.text


@pytest.mark.asyncio
async def test_re_register_drops_functions_no_longer_sent():
    manager = ConnectionManager()
    await _connect(manager, "app", ["old", "kept"])
    await manager._register_routes(
        "app", KEY, [FunctionMetadata(name="kept", parameters={}, return_type="str")], []
    )

    assert not manager.has_local_route(PROJECT, ENV, "old")
    assert manager.has_local_route(PROJECT, ENV, "kept")


@pytest.mark.asyncio
async def test_metric_rpc_reaches_the_connection_with_the_metric():
    manager = ConnectionManager()
    await _connect(manager, "app", ["chat"], metrics=["tone"])
    await _connect(manager, "other", ["other_chat"])

    await manager._handle_rpc_request(
        {
            "request_id": "run-m",
            "request_type": "execute_metric",
            "metric_name": "tone",
            "inputs": {},
            "project_id": PROJECT,
            "environment": ENV,
        }
    )

    sent = manager._connections["app"].send_json.await_args.args[0]
    assert sent["metric_name"] == "tone"
    manager._connections["other"].send_json.assert_not_awaited()


@pytest.mark.asyncio
async def test_test_rpc_reaches_the_connection_with_the_function():
    manager = ConnectionManager()
    await _connect(manager, "travel", ["travel_chat"])
    await _connect(manager, "research", ["research_chat"])

    await manager._handle_rpc_request(
        {
            "request_id": "run-t",
            "function_name": "travel_chat",
            "inputs": {},
            "project_id": PROJECT,
            "environment": ENV,
        }
    )

    assert _sent_to(manager, "travel") == ["travel_chat"]
    manager._connections["research"].send_json.assert_not_awaited()


# --- Redis mirror ---


@pytest.mark.asyncio
async def test_each_function_gets_a_redis_route(redis):
    manager = ConnectionManager()
    await _connect(manager, "travel", ["travel_chat"])
    await _connect(manager, "research", ["research_chat"])

    assert redis.values[_fn_key("travel_chat")] == manager.worker_id
    assert redis.values[_fn_key("research_chat")] == manager.worker_id
    assert redis.values[redis_route_key(KEY)] == manager.worker_id


@pytest.mark.asyncio
async def test_leaving_releases_only_its_own_redis_routes(redis):
    manager = ConnectionManager()
    await _connect(manager, "travel", ["travel_chat"])
    await _connect(manager, "short-lived", ["probe"])

    await _drop(manager, "short-lived")

    assert _fn_key("probe") not in redis.values
    assert redis.values[_fn_key("travel_chat")] == manager.worker_id
    assert redis.values[redis_route_key(KEY)] == manager.worker_id


@pytest.mark.asyncio
async def test_last_connection_leaving_clears_the_project_route(redis):
    manager = ConnectionManager()
    await _connect(manager, "travel", ["travel_chat"])

    await _drop(manager, "travel")

    assert redis_route_key(KEY) not in redis.values
    assert _fn_key("travel_chat") not in redis.values


@pytest.mark.asyncio
async def test_another_replica_claims_a_released_route_on_its_heartbeat(redis):
    """Two backend replicas each hold a connection of the same app."""
    here = ConnectionManager()
    there = ConnectionManager()
    await _connect(there, "replica-a", ["chat"])
    await _connect(here, "replica-b", ["chat"])
    assert redis.values[_fn_key("chat")] == here.worker_id

    await _drop(here, "replica-b")
    assert _fn_key("chat") not in redis.values

    await there._refresh_routes("replica-a")
    assert redis.values[_fn_key("chat")] == there.worker_id
    assert redis.values[redis_route_key(KEY)] == there.worker_id


@pytest.mark.asyncio
async def test_leaving_keeps_a_route_another_replica_took(redis):
    here = ConnectionManager()
    await _connect(here, "replica-a", ["chat"])
    redis.values[_fn_key("chat")] = "other-replica"

    await _drop(here, "replica-a")

    assert redis.values[_fn_key("chat")] == "other-replica"


@pytest.mark.asyncio
async def test_failed_send_hands_the_route_to_the_next_connection(redis):
    manager = ConnectionManager()
    await _connect(manager, "replica-a", ["chat"])
    await _connect(manager, "replica-b", ["chat"])
    manager._connections["replica-b"].send_json.side_effect = ConnectionError("gone")

    await manager._handle_rpc_request(
        {
            "request_id": "run-1",
            "function_name": "chat",
            "inputs": {},
            "project_id": PROJECT,
            "environment": ENV,
        }
    )

    assert manager._routes.owner(name_route(KEY, RouteKind.FUNCTION, "chat")) == "replica-a"
    assert redis.values[_fn_key("chat")] == manager.worker_id


@pytest.mark.asyncio
async def test_status_reads_functions_on_every_replica(redis):
    here = ConnectionManager()
    there = ConnectionManager()
    await _connect(there, "research", ["research_chat"])
    await _connect(here, "travel", ["travel_chat"])

    status = await here.environment_status(PROJECT, ENV)
    assert status.connected is True
    assert status.functions == ["research_chat", "travel_chat"]

    empty = await here.environment_status(PROJECT, "development")
    assert empty.connected is False
    assert empty.functions == []
