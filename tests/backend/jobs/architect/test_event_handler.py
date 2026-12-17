"""Tests for the Architect agent event handler and attachment helpers."""

import base64
from unittest.mock import MagicMock, patch

import pytest

from rhesis.backend.app.schemas.websocket import (
    ChannelTarget,
    EventType,
)
from rhesis.backend.app.services.architect.attachments import process_attachments
from rhesis.backend.app.services.architect.event_handler import (
    WebSocketEventHandler,
    _safe_preview,
    _tool_description,
)
from rhesis.sdk.agents.errors import format_user_facing_error

_HANDLER_MODULE = "rhesis.backend.app.services.architect.event_handler"

# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture
def session_id():
    return "test-session-123"


@pytest.fixture
def handler(session_id):
    return WebSocketEventHandler(session_id)


# ---------------------------------------------------------------------------
# WebSocketEventHandler — construction
# ---------------------------------------------------------------------------


class TestWebSocketEventHandlerInit:
    def test_channel_set(self, handler, session_id):
        assert handler.channel == f"architect:{session_id}"

    def test_target_is_channel(self, handler, session_id):
        assert isinstance(handler._target, ChannelTarget)
        assert handler._target.channel == f"architect:{session_id}"


# ---------------------------------------------------------------------------
# WebSocketEventHandler — event methods
# ---------------------------------------------------------------------------


class TestWebSocketEventHandlerEvents:
    """Each async handler should call publish with the right event type."""

    @pytest.mark.asyncio
    async def test_on_agent_start(self, handler):
        with patch.object(handler, "publish") as mock_pub:
            await handler.on_agent_start(query="hello world")

        mock_pub.assert_called_once()
        event_type, payload = mock_pub.call_args[0]
        assert event_type == EventType.ARCHITECT_THINKING
        assert payload["query"] == "hello world"
        assert payload["status"] == "started"

    @pytest.mark.asyncio
    async def test_on_agent_start_truncates_query(self, handler):
        long_query = "x" * 500
        with patch.object(handler, "publish") as mock_pub:
            await handler.on_agent_start(query=long_query)

        payload = mock_pub.call_args[0][1]
        assert len(payload["query"]) == 200

    @pytest.mark.asyncio
    async def test_on_iteration_start(self, handler):
        with patch.object(handler, "publish") as mock_pub:
            await handler.on_iteration_start(iteration=3)

        event_type, payload = mock_pub.call_args[0]
        assert event_type == EventType.ARCHITECT_THINKING
        assert payload["iteration"] == 3
        assert payload["status"] == "thinking"

    @pytest.mark.asyncio
    async def test_on_tool_start(self, handler):
        with patch.object(handler, "publish") as mock_pub:
            with patch(
                f"{_HANDLER_MODULE}._tool_description",
                return_value="List tests",
            ):
                await handler.on_tool_start(
                    tool_name="list_tests",
                    arguments={"name": "safety"},
                )

        event_type, payload = mock_pub.call_args[0]
        assert event_type == EventType.ARCHITECT_TOOL_START
        assert payload["tool"] == "list_tests"
        assert "description" in payload
        assert "args" in payload

    @pytest.mark.asyncio
    async def test_on_tool_end_success(self, handler):
        result = MagicMock(success=True, content="found 5 items")
        with patch.object(handler, "publish") as mock_pub:
            with patch(
                f"{_HANDLER_MODULE}._tool_description",
                return_value="List tests",
            ):
                await handler.on_tool_end(tool_name="list_tests", result=result)

        event_type, payload = mock_pub.call_args[0]
        assert event_type == EventType.ARCHITECT_TOOL_END
        assert payload["tool"] == "list_tests"
        assert payload["success"] is True
        assert "found 5 items" in payload["preview"]

    @pytest.mark.asyncio
    async def test_on_tool_end_failure(self, handler):
        result = MagicMock(success=False, content="", error="Field required")
        with patch.object(handler, "publish") as mock_pub:
            with patch(
                f"{_HANDLER_MODULE}._tool_description",
                return_value="List tests",
            ):
                await handler.on_tool_end(tool_name="list_tests", result=result)

        payload = mock_pub.call_args[0][1]
        assert payload["success"] is False
        # The chat shows why it failed, not only that it did.
        assert payload["error"] == "Field required"

    @pytest.mark.asyncio
    async def test_on_tool_end_marks_a_held_back_call_deferred(self, handler):
        """Held back rather than run, so the chat must not show it as a failure."""
        result = MagicMock(
            success=False, content="", error="create_metric was not sent.", deferred=True
        )
        with patch.object(handler, "publish") as mock_pub:
            with patch(f"{_HANDLER_MODULE}._tool_description", return_value="Creating metric"):
                await handler.on_tool_end(tool_name="create_metric", result=result)

        payload = mock_pub.call_args[0][1]
        assert payload["success"] is False
        assert payload["deferred"] is True

    @pytest.mark.asyncio
    async def test_on_tool_end_leaves_a_real_failure_undeferred(self, handler):
        result = MagicMock(success=False, content="", error="Field required", deferred=False)
        with patch.object(handler, "publish") as mock_pub:
            with patch(f"{_HANDLER_MODULE}._tool_description", return_value="List tests"):
                await handler.on_tool_end(tool_name="list_tests", result=result)

        assert "deferred" not in mock_pub.call_args[0][1]

    @pytest.mark.asyncio
    async def test_on_tool_end_names_what_a_chart_shows(self, handler):
        """The finished row read "Show Chart", with nothing about what was charted."""
        result = MagicMock(success=True, content="Charted")
        with patch.object(handler, "publish") as mock_pub:
            with patch(f"{_HANDLER_MODULE}._get_tool_labels", return_value={}):
                await handler.on_tool_end(
                    tool_name="show_chart",
                    result=result,
                    arguments={"title": "Pass rate by topic"},
                )

        assert mock_pub.call_args[0][1]["description"] == "Show chart: Pass rate by topic"

    @pytest.mark.asyncio
    async def test_on_mode_change(self, handler):
        with patch.object(handler, "publish") as mock_pub:
            await handler.on_mode_change(old_mode="discovery", new_mode="planning")

        event_type, payload = mock_pub.call_args[0]
        assert event_type == EventType.ARCHITECT_MODE_CHANGE
        assert payload["old_mode"] == "discovery"
        assert payload["new_mode"] == "planning"

    @pytest.mark.asyncio
    async def test_on_plan_update_with_markdown(self, handler):
        plan = MagicMock()
        plan.to_markdown.return_value = "# Plan\n- step 1"
        with patch.object(handler, "publish") as mock_pub:
            await handler.on_plan_update(plan=plan)

        event_type, payload = mock_pub.call_args[0]
        assert event_type == EventType.ARCHITECT_PLAN_UPDATE
        assert payload["plan"] == "# Plan\n- step 1"

    @pytest.mark.asyncio
    async def test_on_plan_update_without_markdown(self, handler):
        plan = "plain string plan"
        with patch.object(handler, "publish") as mock_pub:
            await handler.on_plan_update(plan=plan)

        payload = mock_pub.call_args[0][1]
        assert payload["plan"] == "plain string plan"

    @pytest.mark.asyncio
    async def test_on_error(self, handler):
        err = ValueError("something broke")
        with patch.object(handler, "publish") as mock_pub:
            await handler.on_error(error=err)

        event_type, payload = mock_pub.call_args[0]
        assert event_type == EventType.ARCHITECT_ERROR
        assert payload["error"] == "something broke"
        assert payload["error_type"] == "ValueError"
        assert payload["error_code"] is None

    @pytest.mark.asyncio
    async def test_on_error_model_not_configured_has_code(self, handler):
        err = ValueError("RHESIS_API_KEY is not set")
        with patch.object(handler, "publish") as mock_pub:
            await handler.on_error(error=err)

        payload = mock_pub.call_args[0][1]
        assert payload["error_code"] == "model_not_configured"
        assert "Models page" in payload["error"]

    @pytest.mark.asyncio
    async def test_on_error_sanitizes_provider_traceback(self, handler):
        err = RuntimeError(
            "litellm.APIConnectionError: connection failed\n"
            "Traceback (most recent call last):\n"
            '  File "/app/litellm/main.py", line 639, in acompletion\n'
            "    response = await init_response\n"
        )
        with patch.object(handler, "publish") as mock_pub:
            await handler.on_error(error=err)

        payload = mock_pub.call_args[0][1]
        assert "Traceback" not in payload["error"]
        assert "litellm" not in payload["error"]

    @pytest.mark.asyncio
    async def test_on_agent_end_is_noop(self, handler):
        with patch.object(handler, "publish") as mock_pub:
            await handler.on_agent_end(result="done")

        mock_pub.assert_not_called()


# ---------------------------------------------------------------------------
# Streaming event handlers
# ---------------------------------------------------------------------------


class TestWebSocketEventHandlerStreaming:
    @pytest.mark.asyncio
    async def test_on_stream_start(self, handler):
        with patch.object(handler, "publish") as mock_pub:
            await handler.on_stream_start(needs_confirmation=True)

        event_type, payload = mock_pub.call_args[0]
        assert event_type == EventType.ARCHITECT_STREAM_START
        assert payload["needs_confirmation"] is True

    @pytest.mark.asyncio
    async def test_on_stream_start_default(self, handler):
        with patch.object(handler, "publish") as mock_pub:
            await handler.on_stream_start()

        payload = mock_pub.call_args[0][1]
        assert payload["needs_confirmation"] is False

    @pytest.mark.asyncio
    async def test_on_text_chunk(self, handler):
        with patch.object(handler, "publish") as mock_pub:
            await handler.on_text_chunk(chunk="Hello ")

        event_type, payload = mock_pub.call_args[0]
        assert event_type == EventType.ARCHITECT_TEXT_CHUNK
        assert payload["chunk"] == "Hello "

    @pytest.mark.asyncio
    async def test_on_stream_end_success(self, handler):
        with patch.object(handler, "publish") as mock_pub:
            await handler.on_stream_end(content="full response text")

        event_type, payload = mock_pub.call_args[0]
        assert event_type == EventType.ARCHITECT_STREAM_END
        assert payload["content"] == "full response text"
        assert payload["error"] is None

    @pytest.mark.asyncio
    async def test_on_stream_end_with_error(self, handler):
        with patch.object(handler, "publish") as mock_pub:
            await handler.on_stream_end(content="partial", error="LLM timeout")

        payload = mock_pub.call_args[0][1]
        assert payload["content"] == "partial"
        assert payload["error"] == format_user_facing_error("LLM timeout")


# ---------------------------------------------------------------------------
# publish integration
# ---------------------------------------------------------------------------


class TestPublishIntegration:
    def test_publish_calls_publish_event(self, handler):
        with patch(f"{_HANDLER_MODULE}.publish_event") as mock_pe:
            handler.publish(EventType.ARCHITECT_THINKING, {"status": "ok"})

        mock_pe.assert_called_once()
        msg, target = mock_pe.call_args[0]
        assert msg.type == EventType.ARCHITECT_THINKING
        assert msg.payload == {"status": "ok"}
        assert isinstance(target, ChannelTarget)


# ---------------------------------------------------------------------------
# Helper functions
# ---------------------------------------------------------------------------


class TestToolDescription:
    def test_with_label_and_name(self):
        with patch(
            f"{_HANDLER_MODULE}._get_tool_labels",
            return_value={"create_test": "Create test"},
        ):
            desc = _tool_description("create_test", {"name": "safety suite"})

        assert desc == "Create test: safety suite"

    def test_with_label_and_prompt(self):
        with patch(
            f"{_HANDLER_MODULE}._get_tool_labels",
            return_value={"search": "Search"},
        ):
            desc = _tool_description("search", {"prompt": "find safety tests"})

        assert desc == "Search: find safety tests"

    def test_long_prompt_truncated(self):
        long_prompt = "a" * 200
        with patch(
            f"{_HANDLER_MODULE}._get_tool_labels",
            return_value={"search": "Search"},
        ):
            desc = _tool_description("search", {"prompt": long_prompt})

        # 80 chars + "..."
        assert desc == f"Search: {'a' * 80}..."

    def test_fallback_label(self):
        with patch(
            f"{_HANDLER_MODULE}._get_tool_labels",
            return_value={},
        ):
            desc = _tool_description("list_test_sets", {})

        assert desc == "List Test Sets"

    def test_name_takes_priority_over_prompt(self):
        with patch(
            f"{_HANDLER_MODULE}._get_tool_labels",
            return_value={"t": "T"},
        ):
            desc = _tool_description("t", {"name": "my-name", "prompt": "my-prompt"})

        assert desc == "T: my-name"


class TestSafePreview:
    def test_dict_input(self):
        result = _safe_preview({"key": "value", "num": 42})
        assert result == {"key": "value", "num": 42}

    def test_long_string_truncated(self):
        result = _safe_preview({"data": "x" * 500}, max_len=100)
        assert len(result["data"]) == 100

    def test_non_dict_input(self):
        result = _safe_preview("plain string")
        assert "value" in result
        assert result["value"] == "plain string"

    def test_bool_preserved(self):
        result = _safe_preview({"flag": True})
        assert result["flag"] is True


class TestProcessAttachments:
    """``process_attachments`` produces dicts compatible with the rest of
    the pipeline (``filename``, ``content_type``, ``extracted_text``) —
    NOT the legacy ``content`` key.
    """

    _EXTRACT_PATH = "rhesis.sdk.services.extractor.extract_with_vision_fallback"

    def test_returns_none_for_empty_input(self):
        assert process_attachments(None) is None
        assert process_attachments({}) is None

    def test_files_produce_extracted_text_key(self):
        b64_data = base64.b64encode(b"%PDF-fake").decode("ascii")
        attachments = {
            "files": [
                {
                    "filename": "deck.pdf",
                    "content_type": "application/pdf",
                    "data": b64_data,
                }
            ]
        }

        with patch(self._EXTRACT_PATH, return_value="3 microservices"):
            result = process_attachments(attachments)

        assert result is not None
        assert "files" in result
        f = result["files"][0]
        assert f["filename"] == "deck.pdf"
        assert f["content_type"] == "application/pdf"
        assert f["extracted_text"] == "3 microservices"
        assert "content" not in f

    def test_extraction_failure_falls_back_to_marker_in_extracted_text(self):
        b64_data = base64.b64encode(b"%PDF-fake").decode("ascii")
        attachments = {
            "files": [
                {"filename": "broken.pdf", "content_type": "application/pdf", "data": b64_data}
            ]
        }

        with patch(self._EXTRACT_PATH, side_effect=RuntimeError("LLM down")):
            result = process_attachments(attachments)

        f = result["files"][0]
        assert "could not extract" in f["extracted_text"].lower()
        assert "content" not in f

    def test_mentions_pass_through(self):
        attachments = {"mentions": [{"type": "test", "id": "t-1", "display": "a"}]}
        result = process_attachments(attachments)
        assert result == {"mentions": attachments["mentions"]}
