"""@probe: registration, the connector messages, and reading state for the backend."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from rhesis.dev_cycle import MAX_PROBE_STATE_BYTES

from rhesis.sdk import ProbeContext, ProbePhase, probe
from rhesis.sdk.connector import manager as manager_module
from rhesis.sdk.connector.executor import TestExecutor
from rhesis.sdk.connector.manager import ConnectorManager
from rhesis.sdk.connector.outbox import run_id_of
from rhesis.sdk.connector.schemas import ProbeResultMessage, ResultAckMessage

CONTEXT = ProbeContext("run-1", "test-1", 2, ProbePhase.AFTER)


@pytest.fixture
def manager(monkeypatch):
    monkeypatch.setattr(manager_module, "read_code_state", lambda: {"git_sha": "abc"})
    mgr = ConnectorManager(
        api_key="k", project_id="p", environment="local", base_url="http://localhost:8080"
    )
    mgr._connection = AsyncMock()
    return mgr


@pytest.fixture
def client(monkeypatch):
    import importlib

    # The package's `probe` attribute is the decorator, which hides the module of that name.
    probe_module = importlib.import_module("rhesis.sdk.decorators.probe")
    fake = MagicMock()
    monkeypatch.setattr(probe_module, "require_default_client", lambda _name: fake)
    monkeypatch.setattr(probe_module, "is_client_disabled", lambda: False)
    return fake


def _request(name="refunds", phase="after"):
    return {
        "type": "execute_probe",
        "probe_run_id": "pr-1",
        "probe_name": name,
        "phase": phase,
        "context": {"test_run_id": "run-1", "test_id": "test-1", "repeat_index": 2},
    }


class TestDecorator:
    def test_registers_name_and_partitioning(self, client):
        @probe(partitioned=True, description="Refunds of this test")
        def refunds(ctx: ProbeContext) -> dict:
            return {}

        name, func, metadata = client.register_probe.call_args.args
        assert (name, func) == ("refunds", refunds)
        assert metadata == {
            "description": "Refunds of this test",
            "partitioned": True,
            "takes_context": True,
        }

    def test_defaults_to_not_partitioned_and_may_take_nothing(self, client):
        @probe(name="orders")
        def read_all() -> dict:
            return {}

        name, _, metadata = client.register_probe.call_args.args
        assert name == "orders"
        assert metadata["partitioned"] is False and metadata["takes_context"] is False

    def test_more_than_one_parameter_is_refused(self, client):
        with pytest.raises(TypeError, match="one parameter"):

            @probe()
            def bad(ctx, other):
                return {}

    def test_tag_matches_current_test(self):
        assert CONTEXT.tag == "run-1:test-1:2"


class TestExecutor_:
    @pytest.mark.asyncio
    async def test_sync_and_async_probes_return_their_state(self):
        async def async_probe(ctx):
            return {"tag": ctx.tag}

        sync = await TestExecutor().execute_probe(lambda ctx: {"n": 1}, "p", CONTEXT, True)
        asynchronous = await TestExecutor().execute_probe(async_probe, "p", CONTEXT, True)
        no_context = await TestExecutor().execute_probe(lambda: {"n": 2}, "p", CONTEXT, False)

        assert sync["status"] == "success" and sync["state"] == {"n": 1}
        assert asynchronous["state"] == {"tag": "run-1:test-1:2"}
        assert no_context["state"] == {"n": 2}

    @pytest.mark.asyncio
    async def test_a_value_that_is_not_an_object_fails_clearly(self):
        result = await TestExecutor().execute_probe(lambda ctx: [1, 2], "p", CONTEXT, True)
        assert result["status"] == "error" and "must return a dict" in result["error"]

    @pytest.mark.asyncio
    async def test_an_oversize_state_names_the_limit(self):
        big = {"x": "y" * (MAX_PROBE_STATE_BYTES + 1)}
        result = await TestExecutor().execute_probe(lambda ctx: big, "p", CONTEXT, True)
        assert result["status"] == "error" and "256 KB limit" in result["error"]

    @pytest.mark.asyncio
    async def test_an_exception_is_reported_with_its_class(self):
        def broken(ctx):
            raise ConnectionError("db down")

        result = await TestExecutor().execute_probe(broken, "p", CONTEXT, True)
        assert result["error"] == "ConnectionError: db down" and result["state"] is None


class TestConnector:
    @pytest.mark.asyncio
    async def test_register_carries_probes(self, manager):
        manager._probe_registry.register("refunds", lambda ctx: {}, {"partitioned": True})
        await manager._send_registration()
        sent = manager._connection.send.call_args[0][0]
        assert sent["probes"] == [{"name": "refunds", "description": "", "partitioned": True}]

    @pytest.mark.asyncio
    async def test_execute_probe_answers_with_the_state(self, manager):
        seen = {}

        def refunds(ctx):
            seen["ctx"] = ctx
            return {"orders/A17": {"refunds": 1}}

        manager._probe_registry.register("refunds", refunds, {"takes_context": True})
        await manager._handle_probe_request(_request())

        sent = manager._connection.send.call_args[0][0]
        assert ProbeResultMessage(**sent).state == {"orders/A17": {"refunds": 1}}
        assert sent["probe_run_id"] == "pr-1" and sent["status"] == "success"
        assert seen["ctx"].phase is ProbePhase.AFTER and seen["ctx"].repeat_index == 2

    @pytest.mark.asyncio
    async def test_an_unknown_probe_answers_with_an_error(self, manager):
        await manager._handle_probe_request(_request(name="missing"))
        sent = manager._connection.send.call_args[0][0]
        assert sent["status"] == "error" and "missing" in sent["error"]

    @pytest.mark.asyncio
    @pytest.mark.parametrize("phase, repeat", [("during", 0), ("after", "two")])
    async def test_a_bad_request_answers_with_an_error(self, manager, phase, repeat):
        # Raising here would leave the backend waiting for its RPC timeout.
        manager._probe_registry.register("refunds", lambda ctx: {}, {"takes_context": True})
        request = _request(phase=phase)
        request["context"]["repeat_index"] = repeat
        await manager._handle_probe_request(request)
        sent = manager._connection.send.call_args[0][0]
        assert sent["probe_run_id"] == "pr-1" and sent["status"] == "error"
        assert "Invalid probe request" in sent["error"]

    @pytest.mark.asyncio
    async def test_probe_results_wait_for_their_ack(self, manager):
        manager._outbox.acks = True
        manager._probe_registry.register("refunds", lambda ctx: {}, {"takes_context": True})
        await manager._handle_probe_request(_request())
        assert "pr-1" in manager._outbox

        await manager._handle_message(ResultAckMessage(probe_run_id="pr-1").model_dump())
        assert "pr-1" not in manager._outbox

    def test_outbox_keys_probe_results_by_their_run(self):
        assert run_id_of({"probe_run_id": "pr-9"}) == "pr-9"
