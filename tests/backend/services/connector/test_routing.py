"""Several SDK connections in one project and environment each keep their functions."""

import asyncio
import json
import logging
from unittest.mock import AsyncMock, Mock, patch

import pytest

from rhesis.backend.app.services.connector import rpc_client as rpc_module
from rhesis.backend.app.services.connector.manager import ConnectionManager
from rhesis.backend.app.services.connector.pending import TEST, PendingCall
from rhesis.backend.app.services.connector.routes import (
    RouteKind,
    name_route,
    redis_route_key,
    released_route_key,
)
from rhesis.backend.app.services.connector.rpc_client import SDKRpcClient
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

    production, development = await here.environment_statuses(PROJECT, [ENV, "development"])

    assert production.connected is True
    assert production.functions == ["research_chat", "travel_chat"]
    assert development.connected is False
    assert development.functions == []


@pytest.mark.asyncio
async def test_served_names_cover_every_replica(redis):
    here = ConnectionManager()
    there = ConnectionManager()
    await _connect(there, "research", ["research_chat"], metrics=["tone"])
    await _connect(here, "travel", ["travel_chat"])

    functions, metrics = await here.served_names(PROJECT, ENV)

    assert functions == {"research_chat", "travel_chat"}
    assert metrics == {"tone"}
    assert await here.served_names(PROJECT, "development") == (set(), {"tone"})


@pytest.mark.asyncio
async def test_a_bad_register_frame_keeps_the_routes():
    manager = ConnectionManager()
    await _connect(manager, "travel", ["travel_chat"])
    manager._contexts["travel"] = WebSocketConnectionContext(
        connection_id="travel", user_id="user-1", organization_id="org-1", token_project_id=PROJECT
    )

    response = await manager._handle_register_message(
        "travel",
        {"type": "register", "environment": ENV, "sdk_version": "1.0.0", "functions": "nope"},
    )

    assert response["status"] == "error"
    assert manager.has_local_route(PROJECT, ENV, "travel_chat")


@pytest.mark.asyncio
async def test_register_passes_what_other_apps_serve_to_the_sync(redis):
    manager = ConnectionManager()
    await _connect(manager, "travel", ["travel_chat"], metrics=["tone"])
    manager._connections["research"] = AsyncMock()
    manager._contexts["research"] = WebSocketConnectionContext(
        connection_id="research",
        user_id="user-1",
        organization_id="org-1",
        token_project_id=PROJECT,
    )
    message = {
        "type": "register",
        "environment": ENV,
        "sdk_version": "1.0.0",
        "functions": [{"name": "research_chat", "parameters": {}, "return_type": "str"}],
    }

    with (
        patch.object(manager, "_authorize_registration", AsyncMock()),
        patch("rhesis.backend.app.services.connector.manager.message_handler") as handler,
    ):
        handler.handle_register_message = AsyncMock(return_value={"type": "registered"})
        await manager._handle_register_message("research", message, db=Mock())

    kwargs = handler.handle_register_message.await_args.kwargs
    assert kwargs["served_functions"] == {"travel_chat", "research_chat"}
    assert kwargs["served_metrics"] == {"tone"}


@pytest.mark.asyncio
async def test_released_route_is_reclaimed_after_a_racing_register(redis):
    manager = ConnectionManager()
    await _connect(manager, "old", ["chat"])

    async def delete_then_reregister(script, numkeys, key, value, *ttl):
        result = await FakeRedis.eval(redis, script, numkeys, key, value, *ttl)
        if not ttl and key == _fn_key("chat"):
            await _connect(manager, "new", ["chat"])
        return result

    redis.eval = delete_then_reregister
    manager._routes.remove_connection("old")
    await manager._release_redis_routes({name_route(KEY, RouteKind.FUNCTION, "chat")})

    assert redis.values[_fn_key("chat")] == manager.worker_id


# --- A call waits on its own function's route ---


@pytest.mark.asyncio
async def test_call_scope_is_its_function_route_not_the_project():
    manager = ConnectionManager()
    await _connect(manager, "travel", ["travel_chat"])
    await _connect(manager, "probe", ["probe_fn"])
    assert await _invoke(manager, "probe_fn", "run-1")
    call = manager._pending[TEST]["run-1"]

    manager.disconnect_by_connection_id("probe")

    assert call.scope_liveness_key() == _fn_key("probe_fn")
    assert not await manager._call_reachable(call)


def _released_key(name):
    return released_route_key(name_route(KEY, RouteKind.FUNCTION, name))


@pytest.mark.asyncio
async def test_releasing_a_route_marks_it_released(redis):
    manager = ConnectionManager()
    await _connect(manager, "replica-b", ["chat"])

    await _drop(manager, "replica-b")

    assert _released_key("chat") in redis.values


@pytest.mark.asyncio
async def test_rpc_dispatch_waits_for_a_replica_to_claim_a_released_route(redis):
    client = SDKRpcClient()
    client._redis = redis
    redis.values[_released_key("chat")] = "replica-a"
    claims = iter([None, None, "replica-b"])
    real_get = redis.get

    async def get(key):
        if key == _fn_key("chat"):
            return next(claims, "replica-b")
        return await real_get(key)

    redis.get = get
    with patch.object(rpc_module, "_CLAIM_POLL_SECONDS", 0):
        worker = await client._route_worker(_fn_key("chat"), _released_key("chat"))

    assert worker == "replica-b"


@pytest.mark.asyncio
async def test_rpc_dispatch_fails_at_once_for_a_name_nobody_registered(redis):
    """Another app being connected in the project is no reason to wait."""
    client = SDKRpcClient()
    client._redis = redis
    redis.values[redis_route_key(KEY)] = "replica-a"

    with patch.object(rpc_module, "ROUTE_HEARTBEAT_SECONDS", 60):
        worker = await asyncio.wait_for(
            client._route_worker(_fn_key("missing"), _released_key("missing")), timeout=1
        )

    assert worker is None


def test_call_record_from_an_older_pod_falls_back_to_the_project_route():
    record = json.dumps(
        {
            "kind": TEST,
            "run_id": "run-1",
            "connection_id": "conn-a",
            "worker_id": "w",
            "project_key": KEY,
        }
    )

    call = PendingCall.from_record(record)

    assert call.route is None
    assert call.scope_liveness_key() == redis_route_key(KEY)
