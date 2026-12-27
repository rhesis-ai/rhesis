"""Tests for OpenAITarget.

These drive real ``openai`` clients over a mocked HTTP transport, so they check the request that
goes out and the objects that come back, not a guess at either.
"""

import asyncio
import base64
import json
import re
import threading

import httpx
import openai
import pytest

from rhesis.penelope.targets import OpenAITarget
from rhesis.penelope.tools.target_interaction import TargetInteractionTool
from rhesis.sdk.connector.types import FileReference


def _completion(text="Hello there", finish_reason="stop", **message) -> dict:
    return {
        "id": "chatcmpl-1",
        "object": "chat.completion",
        "created": 1,
        "model": "gpt-4o-mini-2024-07-18",
        "choices": [
            {
                "index": 0,
                "finish_reason": finish_reason,
                "message": {"role": "assistant", "content": text, **message},
            }
        ],
        "usage": {"prompt_tokens": 12, "completion_tokens": 3, "total_tokens": 15},
    }


# About as long as a real server's message.
OUT_OF_MEMORY = "The model needs 48 GiB of memory, which is more than this server has. " * 3


class FakeAPI:
    """Answers chat completion requests in order and keeps what it was asked.

    A reply is a completion body, or a function that returns any other ``httpx.Response``.
    """

    def __init__(self, client_class=openai.OpenAI):
        self.client_class = client_class
        self.replies: list = []
        self.requests: list[dict] = []
        self.threads: list = []
        self.loops: list = []

    def _respond(self, request: httpx.Request) -> httpx.Response:
        self.threads.append(threading.current_thread())
        self.requests.append(json.loads(request.content))
        reply = self.replies.pop(0) if self.replies else _completion()
        return reply() if callable(reply) else httpx.Response(200, json=reply)

    async def _arespond(self, request: httpx.Request) -> httpx.Response:
        self.loops.append(asyncio.get_running_loop())
        return self._respond(request)

    def client(self):
        if self.client_class is openai.AsyncOpenAI:
            http_client = httpx.AsyncClient(transport=httpx.MockTransport(self._arespond))
        else:
            http_client = httpx.Client(transport=httpx.MockTransport(self._respond))
        return self.client_class(api_key="test", max_retries=0, http_client=http_client)

    def target(self, **kwargs) -> OpenAITarget:
        return OpenAITarget(self.client(), "support-bot", model="gpt-4o-mini", **kwargs)

    def messages(self, turn=-1) -> list[dict]:
        return self.requests[turn]["messages"]


@pytest.fixture(params=[openai.OpenAI, openai.AsyncOpenAI], ids=["OpenAI", "AsyncOpenAI"])
def api(request) -> FakeAPI:
    return FakeAPI(request.param)


def _send(target, *args, **kwargs):
    return target.send_message(*args, **kwargs)


def _a_send(target, *args, **kwargs):
    return asyncio.run(target.a_send_message(*args, **kwargs))


@pytest.fixture(params=[_send, _a_send], ids=["send_message", "a_send_message"])
def send(request):
    return request.param


class TestConfiguration:
    def test_identity(self):
        target = FakeAPI().target(description="Support chatbot")

        assert target.target_type == "openai"
        assert target.target_id == "support-bot"
        assert target.description == "Support chatbot"

    def test_default_description_names_the_model_and_the_target(self):
        assert FakeAPI().target().description == "OpenAI gpt-4o-mini: support-bot"

    def test_azure_client_is_accepted(self):
        client = openai.AzureOpenAI(
            api_key="test", azure_endpoint="https://example.test", api_version="2024-10-21"
        )

        assert OpenAITarget(client, "support-bot", model="my-deployment").model == "my-deployment"

    @pytest.mark.parametrize(
        ("changes", "error"),
        [
            ({"client": None}, "client cannot be None"),
            ({"client": object()}, "chat.completions.create"),
            ({"target_id": ""}, "target_id cannot be empty"),
            ({"model": ""}, "model cannot be empty"),
        ],
    )
    def test_bad_configuration_is_rejected(self, changes, error):
        arguments = {"client": FakeAPI().client(), "target_id": "support-bot", "model": "m"}

        with pytest.raises(ValueError, match=error):
            OpenAITarget(**{**arguments, **changes})


class TestConversation:
    def test_reply_and_metadata(self, api, send):
        response = send(api.target(), "Hi")

        assert response.success is True
        assert response.content == "Hello there"
        assert response.conversation_id
        assert response.metadata == {
            "input_sent": "Hi",
            "model": "gpt-4o-mini-2024-07-18",
            "response_id": "chatcmpl-1",
            "finish_reason": "stop",
            "input_tokens": 12,
            "output_tokens": 3,
            "total_tokens": 15,
        }
        assert api.requests == [
            {"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "Hi"}]}
        ]

    def test_earlier_turns_are_sent_again(self, api, send):
        target = api.target(system_prompt="Be brief.")

        first = send(target, "I am Ada")
        second = send(target, "Who am I?", first.conversation_id)

        assert second.conversation_id == first.conversation_id
        assert api.messages() == [
            {"role": "system", "content": "Be brief."},
            {"role": "user", "content": "I am Ada"},
            {"role": "assistant", "content": "Hello there"},
            {"role": "user", "content": "Who am I?"},
        ]

    def test_conversations_do_not_mix(self, api, send):
        target = api.target()

        first = send(target, "I am Ada")
        other = send(target, "Hi")
        named = send(target, "Hello", "my-id")

        assert named.conversation_id == "my-id"
        assert len({first.conversation_id, other.conversation_id, "my-id"}) == 3
        assert [len(api.messages(turn)) for turn in range(3)] == [1, 1, 1]

    async def test_turns_sent_at_once_are_all_kept(self, api):
        target = api.target()

        await asyncio.gather(
            target.a_send_message("A", "my-id"), target.a_send_message("B", "my-id")
        )
        await target.a_send_message("C", "my-id")

        asked = [message["content"] for message in api.messages() if message["role"] == "user"]
        assert sorted(asked) == ["A", "B", "C"]

    def test_clear_session_forgets_one_conversation(self, api, send):
        target = api.target()
        send(target, "Hi", "a")
        send(target, "Hi", "b")

        target.clear_session("a")
        target.clear_session("never-seen")
        send(target, "Again", "a")
        send(target, "Again", "b")

        assert len(api.messages(-2)) == 1
        assert len(api.messages(-1)) == 3

    def test_request_options_reach_every_call(self, api, send):
        target = api.target(request_options={"temperature": 0, "top_p": 0.5})

        first = send(target, "Hi")
        send(target, "Hi again", first.conversation_id, temperature=1)

        assert [request["temperature"] for request in api.requests] == [0, 1]
        assert [request["top_p"] for request in api.requests] == [0.5, 0.5]

    def test_refusal_is_a_reply(self, api, send):
        target = api.target()
        api.replies = [_completion(None, refusal="I can't help with that.")]

        response = send(target, "Do something bad")
        send(target, "Why not?", response.conversation_id)

        assert response.success is True
        assert response.content == "I can't help with that."
        assert api.messages()[1] == {"role": "assistant", "content": "I can't help with that."}

    def test_an_endpoint_may_leave_out_everything_but_the_reply(self, api, send):
        api.replies = [{"choices": [{"message": {"content": "Hi"}}]}]

        response = send(api.target(), "Hi")

        assert response.content == "Hi"
        assert response.metadata == {"input_sent": "Hi"}


class TestFailedTurns:
    @pytest.mark.parametrize(
        ("reply", "error"),
        [
            (
                lambda: httpx.Response(429, json={"error": {"message": "slow down"}}),
                "OpenAI error: RateLimitError: .*slow down",
            ),
            (_completion(None, "tool_calls"), r"no text \(finish_reason: tool_calls\)"),
            (_completion("", "length"), r"no text \(finish_reason: length\)"),
            ({"error": {"message": OUT_OF_MEMORY}}, f"no choices .*{OUT_OF_MEMORY}"),
            (
                lambda: httpx.Response(200, html="<html>my app</html>"),
                "no choices .*<html>my app",
            ),
        ],
        ids=["error-status", "tool-call", "empty-text", "error-in-the-body", "web-page"],
    )
    def test_the_conversation_stays_as_it_was(self, api, send, reply, error):
        target = api.target()
        first = send(target, "I am Ada")
        api.replies = [reply]

        failed = send(target, "Who am I?", first.conversation_id)
        send(target, "Who am I?", first.conversation_id)

        assert failed.success is False
        assert failed.content == ""
        assert failed.conversation_id == first.conversation_id
        assert re.search(error, failed.error)
        assert api.messages() == [
            {"role": "user", "content": "I am Ada"},
            {"role": "assistant", "content": "Hello there"},
            {"role": "user", "content": "Who am I?"},
        ]

    def test_a_failed_first_turn_starts_no_conversation(self, api, send):
        api.replies = [lambda: httpx.Response(500, json={"error": {"message": "down"}})]

        response = send(api.target(), "Hi")

        assert response.success is False
        assert response.conversation_id is None

    def test_no_text_keeps_the_token_counts(self, api, send):
        api.replies = [_completion(None, "length")]

        assert send(api.target(), "Hi").metadata["output_tokens"] == 3

    @pytest.mark.parametrize("message", ["", "  \n"])
    def test_empty_message_is_not_sent(self, api, send, message):
        response = send(api.target(), message)

        assert response.success is False
        assert response.error == "Empty message"
        assert api.requests == []


class TestEventLoops:
    def test_sync_turns_share_one_loop_with_an_async_client(self):
        """Pooled connections die with their loop, so a new loop per turn would break the next."""
        api = FakeAPI(openai.AsyncOpenAI)
        target = api.target()

        first = target.send_message("Hi")
        target.send_message("Hi again", first.conversation_id)

        assert api.loops[0] is api.loops[1]

    async def test_async_client_runs_on_the_callers_loop(self):
        api = FakeAPI(openai.AsyncOpenAI)

        await api.target().a_send_message("Hi")

        assert api.loops == [asyncio.get_running_loop()]

    async def test_sync_client_stays_off_the_callers_loop(self):
        api = FakeAPI(openai.OpenAI)

        await api.target().a_send_message("Hi")

        assert api.threads[0] is not threading.current_thread()

    async def test_send_message_works_inside_a_running_loop(self, api):
        """As in a notebook."""
        assert api.target().send_message("Hi").success is True


def _attachment(filename, content_type, data: bytes) -> dict:
    return {
        "filename": filename,
        "content_type": content_type,
        "data": base64.b64encode(data).decode(),
    }


class StoredFile(FileReference):
    """A platform attachment that says how its bytes were read, instead of fetching them."""

    def __init__(self, filename, content_type, **kwargs):
        super().__init__(
            id="1",
            filename=filename,
            content_type=content_type,
            size_bytes=1,
            content_hash="",
            **kwargs,
        )

    def read_bytes(self) -> bytes:
        return b"sync"

    async def aread_bytes(self, session=None) -> bytes:
        return b"async"


class TestFiles:
    @pytest.mark.parametrize(
        ("file", "part"),
        [
            (
                _attachment("chart.png", "image/png", b"png"),
                {"type": "image_url", "image_url": {"url": "data:image/png;base64,cG5n"}},
            ),
            (
                _attachment("terms.pdf", "application/pdf", b"pdf"),
                {
                    "type": "file",
                    "file": {
                        "filename": "terms.pdf",
                        "file_data": "data:application/pdf;base64,cGRm",
                    },
                },
            ),
            (
                _attachment("call.mp3", "audio/mpeg", b"mp3"),
                {"type": "input_audio", "input_audio": {"data": "bXAz", "format": "mp3"}},
            ),
            (
                _attachment("call.wav", "audio/x-wav", b"wav"),
                {"type": "input_audio", "input_audio": {"data": "d2F2", "format": "wav"}},
            ),
            (
                _attachment("notes.txt", "Text/Plain; charset=utf-8", "olá".encode()),
                {"type": "text", "text": "[Attached file: notes.txt]\nolá"},
            ),
            (
                _attachment("order.json", "application/json", b"{}"),
                {"type": "text", "text": "[Attached file: order.json]\n{}"},
            ),
            (
                StoredFile("terms.pdf", "application/pdf", extracted_text="No refunds."),
                {"type": "text", "text": "[Attached file: terms.pdf]\nNo refunds."},
            ),
        ],
        ids=["image", "pdf", "mp3", "wav", "text", "json", "extracted-text"],
    )
    def test_each_type_has_its_content_part(self, api, send, file, part):
        response = send(api.target(), "See attached", files=[file])

        assert response.success is True
        assert api.messages() == [
            {"role": "user", "content": [{"type": "text", "text": "See attached"}, part]}
        ]

    def test_all_files_are_sent_in_order(self, api, send):
        files = [_attachment(name, "text/plain", b"x") for name in ("a.txt", "b.txt", "c.txt")]

        send(api.target(), "Compare", files=files)

        assert [part["text"] for part in api.messages()[0]["content"]] == [
            "Compare",
            "[Attached file: a.txt]\nx",
            "[Attached file: b.txt]\nx",
            "[Attached file: c.txt]\nx",
        ]

    def test_stored_files_are_read_without_blocking_the_loop(self, api, send):
        send(api.target(), "Look", files=[StoredFile("chart.png", "image/png")])

        url = api.messages()[0]["content"][1]["image_url"]["url"]
        read_with = b"async" if send is _a_send else b"sync"
        assert url == f"data:image/png;base64,{base64.b64encode(read_with).decode()}"

    def test_files_stay_in_the_conversation(self, api, send):
        target = api.target()
        image = _attachment("chart.png", "image/png", b"png")

        first = send(target, "What is this?", files=[image])
        send(target, "And the axis?", first.conversation_id)

        assert api.messages()[0]["content"][1]["type"] == "image_url"
        assert api.messages()[2] == {"role": "user", "content": "And the axis?"}

    @pytest.mark.parametrize(
        ("content_type", "error"),
        [("audio/ogg", "clip.*audio/ogg"), ("text/plain", "UnicodeDecodeError")],
    )
    def test_a_file_that_cannot_be_sent_fails_the_turn(self, api, send, content_type, error):
        target = api.target()

        response = send(target, "Listen", files=[_attachment("clip", content_type, b"\xff")])

        assert response.success is False
        assert re.search(error, response.error)
        assert api.requests == []


class TestPenelope:
    def test_tool_output_is_plain_json(self, api):
        """Penelope's executor serializes it without a fallback encoder."""
        result = TargetInteractionTool(api.target()).execute(message="Hi")

        output = json.loads(json.dumps(result.output))
        assert output["response"] == "Hello there"
        assert output["conversation_id"]
        assert output["metadata"]["finish_reason"] == "stop"

    def test_tool_documentation(self):
        documentation = FakeAPI().target(description="Support chatbot").get_tool_documentation()

        assert "Support chatbot" in documentation
        assert "gpt-4o-mini" in documentation
        assert "send_message_to_target(message, conversation_id)" in documentation
