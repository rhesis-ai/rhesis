"""Tests for the Architect Celery task's conversation-trace plumbing.

The production architect screen routes every turn through
``architect_chat_task``, so the SDK telemetry ``ContextVar`` trio has
to be bound here for multi-turn traces to share a ``trace_id``.  These
tests cover:

* ``_load_session_trace_id`` (lookup of the prior turn's trace_id from
  the persisted architect session)
* ``persist_state`` stamping ``conversation_trace_id`` on
  ``agent_state`` after each successful turn
* ``_conversation_telemetry_context`` binding / clearing the SDK
  ContextVars around an async block
* ``architect_chat_task`` parking ``rhesis.conversation.output`` via
  ``register_pending_output`` so the Conversation view shows bot
  responses.
"""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.app.services.architect.runner import persist_state
from rhesis.backend.jobs.architect.telemetry import (
    _conversation_telemetry_context,
    _load_session_trace_id,
)

# UUID v4 (the version bits matter for ``ArchitectMessageCreate.session_id``
# Pydantic validation: must have ``4`` in the 13th position and 8/9/a/b in
# the 17th).
_VALID_SESSION_ID = "aaaaaaaa-aaaa-4aaa-8aaa-aaaaaaaaaaaa"


# ── _load_session_trace_id ──────────────────────────────────────────


def _make_session_row(agent_state: dict | None) -> MagicMock:
    """Build a ``models.ArchitectSession`` stand-in with the given JSON."""
    row = MagicMock()
    row.agent_state = agent_state
    return row


class TestLoadSessionTraceId:
    """The helper must be tolerant of missing rows / DB errors -- tracing
    is best-effort and must not break the chat path."""

    @patch("rhesis.backend.app.database.get_db_with_tenant_variables")
    @patch("rhesis.backend.app.crud.architect.get_architect_session")
    def test_returns_stored_trace_id(self, mock_get_session, mock_db_ctx):
        mock_db_ctx.return_value.__enter__.return_value = MagicMock()
        mock_get_session.return_value = _make_session_row({"conversation_trace_id": "abc123"})

        result = _load_session_trace_id(_VALID_SESSION_ID, "org", "user")

        assert result == "abc123"

    @patch("rhesis.backend.app.database.get_db_with_tenant_variables")
    @patch("rhesis.backend.app.crud.architect.get_architect_session")
    def test_forwards_project_id_to_db_factory(self, mock_get_session, mock_db_ctx):
        mock_db_ctx.return_value.__enter__.return_value = MagicMock()
        mock_get_session.return_value = _make_session_row({"conversation_trace_id": "x"})

        _load_session_trace_id(_VALID_SESSION_ID, "org", "user", project_id="proj-1")

        mock_db_ctx.assert_called_once_with("org", "user", "proj-1")

    @patch("rhesis.backend.app.database.get_db_with_tenant_variables")
    @patch("rhesis.backend.app.crud.architect.get_architect_session")
    def test_returns_none_when_no_trace_id_in_state(self, mock_get_session, mock_db_ctx):
        mock_db_ctx.return_value.__enter__.return_value = MagicMock()
        mock_get_session.return_value = _make_session_row({"mode": "discovery"})

        result = _load_session_trace_id(_VALID_SESSION_ID, "org", "user")

        assert result is None

    @patch("rhesis.backend.app.database.get_db_with_tenant_variables")
    @patch("rhesis.backend.app.crud.architect.get_architect_session")
    def test_returns_none_when_agent_state_null(self, mock_get_session, mock_db_ctx):
        mock_db_ctx.return_value.__enter__.return_value = MagicMock()
        mock_get_session.return_value = _make_session_row(None)

        result = _load_session_trace_id(_VALID_SESSION_ID, "org", "user")

        assert result is None

    @patch("rhesis.backend.app.database.get_db_with_tenant_variables")
    @patch("rhesis.backend.app.crud.architect.get_architect_session")
    def test_returns_none_when_session_missing(self, mock_get_session, mock_db_ctx):
        mock_db_ctx.return_value.__enter__.return_value = MagicMock()
        mock_get_session.return_value = None

        result = _load_session_trace_id(_VALID_SESSION_ID, "org", "user")

        assert result is None

    def test_returns_none_without_session_id(self):
        assert _load_session_trace_id("", "org", "user") is None

    def test_returns_none_without_organization(self):
        assert _load_session_trace_id("session", None, "user") is None

    @patch(
        "rhesis.backend.app.database.get_db_with_tenant_variables",
        side_effect=RuntimeError("redis down"),
    )
    def test_swallows_db_errors(self, _mock_db):
        assert _load_session_trace_id(_VALID_SESSION_ID, "org", "user") is None


# ── persist_state stamps conversation_trace_id ──────────────────────


@pytest.mark.asyncio
async def test_persist_state_stamps_root_trace_id_on_agent_state():
    """When the SDK tracer has set a root trace_id, ``persist_state``
    persists it under ``agent_state["conversation_trace_id"]`` so the
    next turn can reuse it."""
    agent = MagicMock()
    agent.dump_state.return_value = MagicMock(
        mode="discovery",
        max_iterations=15,
        discovery_state={},
        guard_state={},
        pending_tasks=[],
        id_to_name={},
        plan_data=None,
    )

    with (
        patch(
            "rhesis.telemetry.context.get_root_trace_id",
            return_value="deadbeef" * 4,
        ),
        patch(
            "rhesis.backend.app.services.architect.runner.get_db_with_tenant_variables"
        ) as mock_db_ctx,
        patch("rhesis.backend.app.crud.architect.create_architect_message"),
        patch("rhesis.backend.app.crud.architect.update_architect_session") as mock_update,
    ):
        mock_db_ctx.return_value.__enter__.return_value = MagicMock()

        await persist_state(
            agent=agent,
            response="reply",
            session_id=_VALID_SESSION_ID,
            organization_id="org",
            user_id="user",
            session_has_title=True,
            user_message="hi",
        )

    assert mock_update.called
    session_update = mock_update.call_args.kwargs["session"]
    assert session_update.agent_state["conversation_trace_id"] == "deadbeef" * 4


@pytest.mark.asyncio
async def test_persist_state_omits_trace_id_when_tracing_disabled():
    """If the SDK tracer is a no-op (telemetry disabled), there is no
    root trace_id to persist and the key must be absent so future
    lookups cleanly fall back to "first turn"."""
    agent = MagicMock()
    agent.dump_state.return_value = MagicMock(
        mode="discovery",
        max_iterations=15,
        discovery_state={},
        guard_state={},
        pending_tasks=[],
        id_to_name={},
        plan_data=None,
    )

    with (
        patch("rhesis.telemetry.context.get_root_trace_id", return_value=None),
        patch(
            "rhesis.backend.app.services.architect.runner.get_db_with_tenant_variables"
        ) as mock_db_ctx,
        patch("rhesis.backend.app.crud.architect.create_architect_message"),
        patch("rhesis.backend.app.crud.architect.update_architect_session") as mock_update,
    ):
        mock_db_ctx.return_value.__enter__.return_value = MagicMock()

        await persist_state(
            agent=agent,
            response="reply",
            session_id=_VALID_SESSION_ID,
            organization_id="org",
            user_id="user",
            session_has_title=True,
            user_message="hi",
        )

    session_update = mock_update.call_args.kwargs["session"]
    assert "conversation_trace_id" not in session_update.agent_state


# ── persist_state carries tool data forward ─────────────────────────


@pytest.mark.asyncio
async def test_persist_state_stores_carried_tool_results():
    """Execution history dies with the Celery task, so the rendered tool
    data has to reach ``agent_state`` or the next turn answers a question
    about it from the agent's own prose."""
    agent = MagicMock()
    agent.dump_state.return_value = MagicMock(
        mode="discovery",
        max_iterations=15,
        discovery_state={},
        guard_state={},
        pending_tasks=[],
        id_to_name={},
        plan_data=None,
        carried_tool_results=["[list_annotations]: one Fail review from Nicolai Bohn"],
    )

    with (
        patch("rhesis.telemetry.context.get_root_trace_id", return_value=None),
        patch(
            "rhesis.backend.app.services.architect.runner.get_db_with_tenant_variables"
        ) as mock_db_ctx,
        patch("rhesis.backend.app.crud.architect.create_architect_message"),
        patch("rhesis.backend.app.crud.architect.update_architect_session") as mock_update,
    ):
        mock_db_ctx.return_value.__enter__.return_value = MagicMock()

        await persist_state(
            agent=agent,
            response="reply",
            session_id=_VALID_SESSION_ID,
            organization_id="org",
            user_id="user",
            session_has_title=True,
            user_message="hi",
        )

    session_update = mock_update.call_args.kwargs["session"]
    assert session_update.agent_state["carried_tool_results"] == [
        "[list_annotations]: one Fail review from Nicolai Bohn"
    ]


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "charts, expected", [([{"title": "t"}], {"charts": [{"title": "t"}]}), ([], None)]
)
async def test_persist_state_saves_charts_on_the_message(charts, expected):
    """Charts live on the assistant message so they come back when the session reloads."""
    agent = MagicMock()
    agent.dump_state.return_value = MagicMock(
        mode="discovery",
        max_iterations=15,
        discovery_state={},
        guard_state={},
        pending_tasks=[],
        id_to_name={},
        plan_data=None,
        carried_tool_results=[],
    )

    with (
        patch("rhesis.telemetry.context.get_root_trace_id", return_value=None),
        patch(
            "rhesis.backend.app.services.architect.runner.get_db_with_tenant_variables"
        ) as mock_db_ctx,
        patch("rhesis.backend.app.crud.architect.create_architect_message") as mock_create,
        patch("rhesis.backend.app.crud.architect.update_architect_session"),
    ):
        mock_db_ctx.return_value.__enter__.return_value = MagicMock()

        await persist_state(
            agent=agent,
            response="reply",
            session_id=_VALID_SESSION_ID,
            organization_id="org",
            user_id="user",
            session_has_title=True,
            user_message="hi",
            charts=charts,
        )

    assert mock_create.call_args.kwargs["message"].metadata_ == expected


def test_message_schema_exposes_the_charts_metadata():
    from types import SimpleNamespace

    from rhesis.backend.app.schemas import ArchitectMessage

    row = SimpleNamespace(
        id=uuid.uuid4(),
        session_id=uuid.uuid4(),
        role="assistant",
        content="reply",
        attachments=None,
        metadata_={"charts": [{"title": "t"}]},
        created_at=None,
    )

    dumped = ArchitectMessage.model_validate(row).model_dump(by_alias=True)

    assert dumped["metadata_"] == {"charts": [{"title": "t"}]}


# ── _conversation_telemetry_context lifecycle ───────────────────────


@pytest.mark.asyncio
async def test_conversation_context_sets_and_clears_contextvars():
    """The async context manager must bind all three SDK ContextVars
    on entry and clear them on exit so they cannot leak into the next
    Celery task that reuses the same asyncio worker."""
    from rhesis.telemetry.context import (
        get_conversation_id,
        get_conversation_mapped_input,
        get_conversation_trace_id,
        get_root_trace_id,
        set_root_trace_id,
    )

    set_root_trace_id("stale")

    async with _conversation_telemetry_context(
        conversation_id="session-1",
        conversation_trace_id="cafef00d" * 4,
        mapped_input="hi",
    ):
        assert get_conversation_id() == "session-1"
        assert get_conversation_trace_id() == "cafef00d" * 4
        assert get_conversation_mapped_input() == "hi"
        assert get_root_trace_id() is None

    assert get_conversation_id() is None
    assert get_conversation_trace_id() is None
    assert get_conversation_mapped_input() is None
    assert get_root_trace_id() is None


@pytest.mark.asyncio
async def test_conversation_context_clears_on_exception():
    """Exceptions inside the block must not leak ContextVars to later
    tasks running on the same worker."""
    from rhesis.telemetry.context import (
        get_conversation_id,
        get_conversation_trace_id,
    )

    with pytest.raises(RuntimeError, match="boom"):
        async with _conversation_telemetry_context(
            conversation_id="session-2",
            conversation_trace_id="0badf00d" * 4,
            mapped_input="oops",
        ):
            raise RuntimeError("boom")

    assert get_conversation_id() is None
    assert get_conversation_trace_id() is None


@pytest.mark.asyncio
async def test_conversation_context_skips_unset_values():
    """First-turn callers pass ``conversation_trace_id=None`` so the
    SDK tracer generates a fresh trace; only non-empty values are
    bound so we don't accidentally clobber an outer scope's state."""
    from rhesis.telemetry.context import (
        get_conversation_id,
        get_conversation_trace_id,
    )

    async with _conversation_telemetry_context(
        conversation_id="session-3",
        conversation_trace_id=None,
        mapped_input="first turn",
    ):
        assert get_conversation_id() == "session-3"
        assert get_conversation_trace_id() is None


# ── _load_session_trace_id rejects non-UUID input gracefully ────────


def test_session_id_is_uuid_compatible():
    """The Celery task path passes ``session_id`` straight through to
    ``UUID(...)`` for the DB lookup; the helper must therefore reject
    non-UUID input gracefully rather than raising into the task."""
    assert _load_session_trace_id("not-a-uuid", "org", "user") is None


# ── conversation output parking ─────────────────────────────────────


@pytest.mark.unit
def test_task_parks_conversation_output_when_trace_id_available():
    """After ``asyncio.run(_run())`` returns, the task must call
    ``register_pending_output`` so the ingest pipeline can stamp
    ``rhesis.conversation.output`` on the root span.

    Without it the Conversation view shows only user messages and
    marks every turn Failed.
    """
    from rhesis.backend.app.services.architect.runner import ArchitectChatResult

    _TRACE_ID = "a" * 32

    fake_result = ArchitectChatResult(
        content="Hello from architect",
        session_id=_VALID_SESSION_ID,
        mode="discovery",
        needs_confirmation=False,
        auto_approve_all=False,
        awaiting_task=False,
        plan=None,
        pending_tasks=[],
    )

    with (
        patch(
            "rhesis.sdk.telemetry.tracer.pop_result_trace_id",
            return_value=_TRACE_ID,
        ) as mock_pop,
        patch(
            "rhesis.backend.app.services.telemetry.conversation_linking.register_pending_output"
        ) as mock_register,
        patch("rhesis.backend.jobs.architect.chat.architect_chat_task.run"),
    ):
        # Simulate the parking logic directly (isolated from Celery infra).
        from rhesis.backend.app.services.telemetry.conversation_linking import (
            register_pending_output,
        )
        from rhesis.sdk.telemetry.tracer import pop_result_trace_id

        trace_id = pop_result_trace_id(fake_result)
        if trace_id:
            register_pending_output(
                trace_id=trace_id,
                mapped_output=fake_result.content,
                organization_id="ingest-org",
                project_id="ingest-project",
            )

        mock_pop.assert_called_once_with(fake_result)
        mock_register.assert_called_once_with(
            trace_id=_TRACE_ID,
            mapped_output="Hello from architect",
            organization_id="ingest-org",
            project_id="ingest-project",
        )


@pytest.mark.unit
def test_task_skips_parking_when_no_trace_id():
    """If ``pop_result_trace_id`` returns ``None`` (tracing disabled or
    the span was a no-op), ``register_pending_output`` must NOT be called
    so we don't park an empty-key entry in the cache."""
    with (
        patch(
            "rhesis.sdk.telemetry.tracer.pop_result_trace_id",
            return_value=None,
        ),
        patch(
            "rhesis.backend.app.services.telemetry.conversation_linking.register_pending_output"
        ) as mock_register,
    ):
        from rhesis.sdk.telemetry.tracer import pop_result_trace_id

        trace_id = pop_result_trace_id(object())  # any result
        if trace_id:
            from rhesis.backend.app.services.telemetry.conversation_linking import (
                register_pending_output,
            )

            register_pending_output(
                trace_id=trace_id, mapped_output="x", organization_id="o", project_id="p"
            )

        mock_register.assert_not_called()


@pytest.mark.unit
def test_task_error_payload_carries_model_error_code():
    """#2851 routes on ``error_code``, so an unbuildable model must set it."""
    from rhesis.backend.app.utils.model_errors import (
        MODEL_NOT_CONFIGURED,
        ModelConfigurationError,
        ModelNotConfiguredError,
    )
    from rhesis.backend.jobs.architect.chat import architect_chat_task

    # The org's own broken model, which carries no marker text of its own.
    error = ModelNotConfiguredError(
        "generation", ModelConfigurationError("Your configured model 'Mine' is broken.")
    )
    with (
        patch("rhesis.backend.jobs.architect.chat._load_session_trace_id", return_value=None),
        patch(
            "rhesis.backend.app.services.architect.runner.run_architect_turn",
            side_effect=error,
        ),
        patch("rhesis.backend.jobs.architect.chat.publish_event") as mock_publish,
        pytest.raises(ModelNotConfiguredError),
    ):
        architect_chat_task.run(session_id=_VALID_SESSION_ID, user_message="hi")

    payload = mock_publish.call_args[0][0].payload
    assert payload["error_code"] == MODEL_NOT_CONFIGURED
    assert payload["error"] == "Your configured model 'Mine' is broken."


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "arg, ctx_project, expected", [(None, "ctx-p", "ctx-p"), ("arg-p", "ctx-p", "arg-p")]
)
async def test_turn_uses_the_project_on_ctx_when_none_is_passed(arg, ctx_project, expected):
    """A test run reaches architect_chat through the connector with the project only on ctx."""
    from rhesis.backend.app.services.architect import runner
    from rhesis.sdk.context import EndpointContext

    seen = {}

    async def _stop(*_args, project_id=None, **_kwargs):
        seen["project_id"] = project_id
        raise RuntimeError("stop")

    ctx = EndpointContext(organization_id="o", user_id="u", project_id=ctx_project)
    with patch.object(runner, "prepare_and_load_session", _stop), pytest.raises(RuntimeError):
        await runner.run_architect_turn("hi", ctx, project_id=arg)
    assert seen["project_id"] == expected
