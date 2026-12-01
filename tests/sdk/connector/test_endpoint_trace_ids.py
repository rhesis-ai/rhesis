"""An @endpoint function's span carries the platform endpoint id the backend sent."""

from types import SimpleNamespace
from unittest.mock import patch

import pytest
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from rhesis.telemetry.attributes import AIAttributes
from rhesis.telemetry.context import set_root_trace_id

from rhesis.sdk.connector.manager import ConnectorManager
from rhesis.sdk.connector.schemas import REGISTERED_ENDPOINT_IDS
from rhesis.sdk.connector.types import MessageType
from rhesis.sdk.decorators import endpoint
from rhesis.sdk.telemetry import Tracer

ENDPOINT_ID = "5f0c8d4e-1a2b-4c3d-9e8f-001122334455"


@pytest.fixture
def manager():
    return ConnectorManager(
        api_key="test-api-key",
        project_id="test-project",
        environment="development",
        base_url="http://localhost:8080",
    )


def _registered(**fields):
    return {"type": MessageType.REGISTERED.value, "status": "success", **fields}


@pytest.mark.asyncio
async def test_registered_reply_sets_endpoint_ids(manager):
    await manager._handle_message(_registered(**{REGISTERED_ENDPOINT_IDS: {"chat": ENDPOINT_ID}}))

    assert manager.endpoint_id("chat") == ENDPOINT_ID
    assert manager.endpoint_id("other") is None


@pytest.mark.asyncio
async def test_a_reply_without_ids_keeps_the_last_ones(manager):
    # The backend couldn't read them this time.
    await manager._handle_message(_registered(**{REGISTERED_ENDPOINT_IDS: {"chat": ENDPOINT_ID}}))
    await manager._handle_message(_registered())

    assert manager.endpoint_id("chat") == ENDPOINT_ID


@pytest.mark.asyncio
async def test_a_new_reply_replaces_the_ids_and_drops_bad_values(manager):
    await manager._handle_message(_registered(**{REGISTERED_ENDPOINT_IDS: {"chat": ENDPOINT_ID}}))
    await manager._handle_message(
        _registered(**{REGISTERED_ENDPOINT_IDS: {"search": ENDPOINT_ID, "bad": 7}})
    )

    assert manager.endpoint_id("chat") is None
    assert manager.endpoint_id("search") == ENDPOINT_ID
    assert manager.endpoint_id("bad") is None


@pytest.fixture
def exported():
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    tracer = Tracer.__new__(Tracer)
    tracer.tracer = provider.get_tracer("test")
    yield tracer, exporter
    set_root_trace_id(None)


def _client(tracer, manager=None):
    if manager is not None:
        manager._tracer = tracer
    return SimpleNamespace(
        _connector_manager=manager,
        _tracer=tracer,
        register_endpoint=lambda *args, **kwargs: None,
    )


def _span_attributes(exporter):
    [span] = exporter.get_finished_spans()
    return dict(span.attributes)


def test_a_registered_function_stamps_its_endpoint_id(exported, manager):
    tracer, exporter = exported
    manager._endpoint_ids = {"chat": ENDPOINT_ID}
    with patch("rhesis.sdk.decorators._state._default_client", _client(tracer, manager)):

        @endpoint()
        def chat(input: str) -> dict:
            return {"output": input}

        chat("hi")

    assert _span_attributes(exporter)[AIAttributes.ENDPOINT_ID] == ENDPOINT_ID


@pytest.mark.asyncio
async def test_an_async_function_stamps_its_endpoint_id(exported, manager):
    tracer, exporter = exported
    manager._endpoint_ids = {"chat": ENDPOINT_ID}
    with patch("rhesis.sdk.decorators._state._default_client", _client(tracer, manager)):

        @endpoint()
        async def chat(input: str) -> dict:
            return {"output": input}

        await chat("hi")

    assert _span_attributes(exporter)[AIAttributes.ENDPOINT_ID] == ENDPOINT_ID


def test_before_the_backend_replies_no_id_is_stamped(exported, manager):
    tracer, exporter = exported
    with patch("rhesis.sdk.decorators._state._default_client", _client(tracer, manager)):

        @endpoint()
        def chat(input: str) -> dict:
            return {"output": input}

        chat("hi")

    assert AIAttributes.ENDPOINT_ID not in _span_attributes(exporter)


def test_without_a_connector_no_id_is_stamped(exported):
    tracer, exporter = exported
    with patch("rhesis.sdk.decorators._state._default_client", _client(tracer)):

        @endpoint()
        def chat(input: str) -> dict:
            return {"output": input}

        chat("hi")

    assert AIAttributes.ENDPOINT_ID not in _span_attributes(exporter)
