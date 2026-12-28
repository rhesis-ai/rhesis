"""Each exchange's place and source: on the target's sends, and on the spans they make."""

from unittest.mock import AsyncMock, patch
from uuid import uuid4

import pytest
from rhesis.telemetry.attributes import AIAttributes

from rhesis.backend.app.constants import TestExecutionContext as TestContextConstants
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.services.invokers.common.errors import EndpointInvocationError
from rhesis.backend.app.services.invokers.common.schemas import ErrorResponse
from rhesis.backend.app.services.invokers.conversation import (
    conversation_scope,
    get_conversation_store,
)
from rhesis.backend.app.services.invokers.tracing import (
    EndpointAttributes,
    create_endpoint_attributes,
    given_turn_trace,
    turn_attributes,
)
from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget
from rhesis.sdk.spec import MessageSource

PENELOPE_TARGET = "rhesis.backend.jobs.execution.penelope_target"
db_session = object()
TURN_INDEX = TestContextConstants.SpanAttributes.TURN_INDEX
TURN_SOURCE = TestContextConstants.SpanAttributes.TURN_SOURCE


def _endpoint(project_id=None, stateless: bool = True) -> Endpoint:
    mapping = {"messages": "{{ messages }}"} if stateless else {"input": "{{ input }}"}
    return Endpoint(
        id=uuid4(),
        name="Support bot",
        url="https://bot.example.com/chat",
        connection_type="REST",
        method="POST",
        environment="development",
        organization_id=uuid4(),
        project_id=project_id,
        request_mapping=mapping,
    )


def _context() -> dict:
    return {
        "test_run_id": str(uuid4()),
        "test_id": str(uuid4()),
        "test_configuration_id": str(uuid4()),
    }


def _target(endpoint=None, context=None) -> BackendEndpointTarget:
    target = BackendEndpointTarget(
        endpoint=endpoint or _endpoint(project_id=uuid4()),
        organization_id="org-1",
        user_id="user-1",
        test_execution_context=context if context is not None else _context(),
        invoke_max_attempts=1,
    )
    target.endpoint_service = AsyncMock()
    return target


def _sent_contexts(target) -> list:
    return [
        call.kwargs["test_execution_context"]
        for call in target.endpoint_service.invoke_endpoint.await_args_list
    ]


@pytest.mark.asyncio
class TestTargetStamps:
    async def test_each_send_carries_its_index_and_source(self):
        target = _target()
        target.endpoint_service.invoke_endpoint.side_effect = [
            {"output": "one", "conversation_id": "conv-1"},
            {"output": "two", "conversation_id": "conv-1"},
            {"output": "three", "conversation_id": "conv-1"},
        ]

        await target.send_written("first")
        await target.send_written("second")
        await target.a_send_message("third", conversation_id="conv-1")

        contexts = _sent_contexts(target)
        assert [c["turn_index"] for c in contexts] == [0, 1, 2]
        assert [c["turn_source"] for c in contexts] == ["script", "script", "simulated"]
        assert contexts[0]["test_id"] == target.test_execution_context["test_id"]
        assert target.place == 3

    async def test_no_context_sends_none(self):
        target = _target(context={})
        target.endpoint_service.invoke_endpoint.return_value = {"output": "hi"}

        await target.send_written("hello")

        assert _sent_contexts(target) == [None]
        assert target.place == 1

    async def test_second_send_reuses_the_conversation(self):
        target = _target()
        target.endpoint_service.invoke_endpoint.side_effect = [
            {"output": "one", "conversation_id": "conv-1"},
            {"output": "two"},
        ]

        await target.send_written("first")
        await target.send_written("second")

        calls = target.endpoint_service.invoke_endpoint.await_args_list
        assert "conversation_id" not in calls[0].kwargs["input_data"]
        assert calls[1].kwargs["input_data"]["conversation_id"] == "conv-1"
        assert target.conversation_id == "conv-1"

    async def test_trace_id_is_pinned_after_the_first_send(self):
        target = _target()
        target.endpoint_service.invoke_endpoint.side_effect = [
            {"output": "one", "trace_id": "a" * 32},
            {"output": "two", "trace_id": "b" * 32},
        ]

        await target.send_written("first")
        await target.send_written("second")

        calls = target.endpoint_service.invoke_endpoint.await_args_list
        assert calls[0].kwargs["trace_id"] is None
        assert calls[1].kwargs["trace_id"] == "a" * 32
        assert target.trace_id == "a" * 32

    async def test_deferred_trace_is_collected_and_its_id_pinned(self):
        target = _target()
        deferred = given_turn_trace(target._endpoint, "org-1", None, "c" * 32, None, "m", "r")
        target.endpoint_service.invoke_endpoint.return_value = {
            "output": "one",
            "_deferred_trace": deferred,
        }

        result = await target.send_written("first")

        assert target.deferred_traces == [deferred]
        assert target.trace_id == "c" * 32
        assert "_deferred_trace" not in result


@pytest.mark.asyncio
class TestWriteHistory:
    async def test_seeds_the_conversation_and_defers_a_trace(self):
        target = _target()

        target.write_history("Change my address.", "Sure, what is it?")
        target.write_history("12 Rue de Rivoli.", "Done.")

        store = get_conversation_store()
        messages = store.get_messages(
            target.conversation_id, scope=conversation_scope(target._endpoint)
        )
        assert [(m["role"], m["content"]) for m in messages if m["role"] != "system"] == [
            ("user", "Change my address."),
            ("assistant", "Sure, what is it?"),
            ("user", "12 Rue de Rivoli."),
            ("assistant", "Done."),
        ]
        assert target.place == 2
        assert len(target.deferred_traces) == 2
        spans = [trace.otel_span for trace in target.deferred_traces]
        assert {span.trace_id for span in spans} == {target.trace_id}
        assert [span.attributes[TURN_INDEX] for span in spans] == [0, 1]
        assert {span.attributes[TURN_SOURCE] for span in spans} == {"given"}
        assert {span.conversation_id for span in spans} == {target.conversation_id}

    async def test_the_next_send_continues_the_history(self):
        target = _target()
        target.endpoint_service.invoke_endpoint.return_value = {"output": "To Paris."}

        target.write_history("Change my address.", "Sure.")
        await target.send_written("Where will it go?")

        call = target.endpoint_service.invoke_endpoint.await_args
        assert call.kwargs["input_data"]["conversation_id"] == target.conversation_id
        assert call.kwargs["trace_id"] == target.trace_id
        assert call.kwargs["test_execution_context"]["turn_index"] == 1
        assert call.kwargs["test_execution_context"]["turn_source"] == "script"

    async def test_no_project_writes_no_trace(self):
        target = _target(endpoint=_endpoint(project_id=None))

        target.write_history("hi", "hello")

        assert target.deferred_traces == []
        assert target.place == 1


@pytest.mark.asyncio
class TestTargetRecordsEachMessage:
    """The target records every message as it runs: what the stored output's messages are."""

    async def test_history_sent_and_simulated_messages_in_order(self):
        target = _target()
        target.endpoint_service.invoke_endpoint.side_effect = [
            {"output": "To Paris.", "context": ["addresses.md"], "intent": "where"},
            {"output": "Refund started.", "tool_calls": [{"name": "refund"}]},
        ]

        target.write_history("Change my address.", "Sure.")
        await target.send_written("Where will it go?")
        await target.a_send_message("Refund?", conversation_id=target.conversation_id)

        messages = target.messages
        assert [(m.role, m.place, m.source, m.content) for m in messages] == [
            ("user", 0, MessageSource.GIVEN, "Change my address."),
            ("assistant", 0, MessageSource.GIVEN, "Sure."),
            ("user", 1, MessageSource.SCRIPT, "Where will it go?"),
            ("assistant", 1, MessageSource.SCRIPT, "To Paris."),
            ("user", 2, MessageSource.SIMULATED, "Refund?"),
            ("assistant", 2, MessageSource.SIMULATED, "Refund started."),
        ]
        # The history's span is the one the target wrote for it.
        assert messages[0].span_id == target.deferred_traces[0].otel_span.span_id
        assert messages[3].context == ["addresses.md"]
        assert messages[3].fields == {"intent": "where"}
        assert messages[5].tool_calls == [{"name": "refund"}]

    async def test_a_deferred_span_is_the_messages_span(self):
        target = _target()
        deferred = given_turn_trace(target._endpoint, "org-1", None, "c" * 32, None, "m", "r")
        target.endpoint_service.invoke_endpoint.return_value = {
            "output": "one",
            "_deferred_trace": deferred,
        }

        await target.send_written("first")

        assert {m.span_id for m in target.messages} == {deferred.otel_span.span_id}

    async def test_a_failed_simulated_message_is_recorded_with_its_failure(self):
        target = _target()
        target.endpoint_service.invoke_endpoint.side_effect = EndpointInvocationError(
            "Bad Request", transient=False, status_code=400, error_type="http_error"
        )

        response = await target.a_send_message("Hello?")

        assert response.success is False
        _, answer = target.messages
        assert (answer.place, answer.source, answer.content) == (0, MessageSource.SIMULATED, None)
        assert answer.error.message == "Bad Request"

    async def test_returned_files_are_kept_off_the_message(self):
        target = _target()
        returned = {"filename": "a.png", "content_type": "image/png", "data": "aGk="}
        target.endpoint_service.invoke_endpoint.return_value = {
            "output": "Here it is.",
            "output_files": [returned],
        }

        await target.send_written("Draw it")

        assert target.output_files == [returned]
        assert target.last_reply.fields is None


UNAVAILABLE = ErrorResponse(
    error_type="http_error", output="busy", message="HTTP 503", status_code=503
)


@pytest.mark.asyncio
class TestRaiseTransient:
    async def test_batch_default_raises_a_transient_failure(self):
        target = _target()
        target.endpoint_service.invoke_endpoint.return_value = UNAVAILABLE

        # Raised so a run's recovery rounds can try the test again.
        with pytest.raises(EndpointInvocationError):
            await target.send_written("hello")

    async def test_off_returns_the_failure_as_the_result(self):
        target = BackendEndpointTarget(
            endpoint=_endpoint(project_id=uuid4()),
            organization_id="org-1",
            invoke_max_attempts=1,
            raise_transient=False,
        )
        target.endpoint_service = AsyncMock()
        target.endpoint_service.invoke_endpoint.return_value = UNAVAILABLE

        result = await target.send_written("hello")

        assert result["status_code"] == 503
        assert result["error_type"] == "http_error"

    async def test_permanent_failure_is_returned_either_way(self):
        target = _target()
        target.endpoint_service.invoke_endpoint.return_value = ErrorResponse(
            error_type="http_error", output="nope", message="HTTP 404", status_code=404
        )

        result = await target.send_written("hello")

        assert result["status_code"] == 404


@pytest.mark.asyncio
class TestTraceSession:
    """With a session, each exchange's trace is written as it comes instead of collected."""

    async def test_traces_are_written_not_collected(self):
        target = BackendEndpointTarget(
            endpoint=_endpoint(project_id=uuid4()),
            organization_id="org-1",
            test_execution_context=_context(),
            trace_db=db_session,
        )
        deferred = given_turn_trace(target._endpoint, "org-1", None, "e" * 32, None, "m", "r")
        target.endpoint_service = AsyncMock()
        target.endpoint_service.invoke_endpoint.return_value = {
            "output": "ok",
            "_deferred_trace": deferred,
        }
        with patch(f"{PENELOPE_TARGET}.persist_deferred_trace") as persist:
            target.write_history("hi", "hello")
            await target.send_written("next")

        assert target.deferred_traces == []
        assert [c.args[0] for c in persist.call_args_list] == [db_session, db_session]
        assert persist.call_args_list[1].args[1] is deferred


class TestTakesHistory:
    def test_stateless_endpoint_takes_history(self):
        assert _target(endpoint=_endpoint(stateless=True)).takes_history is True

    def test_stateful_endpoint_does_not(self):
        assert _target(endpoint=_endpoint(stateless=False)).takes_history is False


class TestTurnAttributes:
    def test_index_and_source(self):
        assert turn_attributes(2, "simulated") == {TURN_INDEX: 2, TURN_SOURCE: "simulated"}

    def test_no_index_is_no_stamps(self):
        assert turn_attributes(None, "script") == {}


class TestCreateEndpointAttributes:
    def test_stamps_the_turn_when_the_context_has_it(self):
        attrs = create_endpoint_attributes(
            _endpoint(project_id=uuid4()),
            {**_context(), "turn_index": 3, "turn_source": "given"},
        )
        assert attrs[TURN_INDEX] == 3
        assert attrs[TURN_SOURCE] == "given"

    def test_no_turn_stamps_without_them(self):
        attrs = create_endpoint_attributes(_endpoint(project_id=uuid4()), _context())
        assert TURN_INDEX not in attrs
        assert TURN_SOURCE not in attrs


class TestGivenTurnTrace:
    def test_root_span_with_the_written_exchange(self):
        endpoint = _endpoint(project_id=uuid4())
        context = {**_context(), "turn_index": 0, "turn_source": "given"}

        trace = given_turn_trace(
            endpoint, "org-1", context, "d" * 32, "conv-9", "Change my address.", "Sure."
        )

        span = trace.otel_span
        assert span.span_name == "function.given_turn"
        assert span.parent_span_id is None
        assert span.trace_id == "d" * 32
        assert span.conversation_id == "conv-9"
        assert span.project_id == str(endpoint.project_id)
        # Not an invocation: call counts and latency leave it out.
        assert AIAttributes.OPERATION_TYPE not in span.attributes
        assert span.attributes[EndpointAttributes.CONVERSATION_INPUT] == "Change my address."
        assert span.attributes[EndpointAttributes.CONVERSATION_OUTPUT] == "Sure."
        assert span.attributes[TURN_INDEX] == 0
        assert span.attributes[TURN_SOURCE] == "given"
        assert trace.trace_id == "d" * 32
        assert trace.organization_id == "org-1"
        assert trace.spans == [span]

    def test_none_without_a_project(self):
        trace = given_turn_trace(
            _endpoint(project_id=None), "org-1", _context(), "d" * 32, None, "m", "r"
        )
        assert trace is None


@pytest.mark.asyncio
async def test_a_sent_messages_stamp_reaches_the_invocation_span():
    """The context a send carries is what create_endpoint_attributes stamps on its span."""
    target = _target()
    target.endpoint_service.invoke_endpoint.return_value = {"output": "ok"}

    await target.send_written("hello")

    context = target.endpoint_service.invoke_endpoint.await_args.kwargs["test_execution_context"]
    attrs = create_endpoint_attributes(target._endpoint, context)
    assert attrs[TURN_INDEX] == 0
    assert attrs[TURN_SOURCE] == "script"
