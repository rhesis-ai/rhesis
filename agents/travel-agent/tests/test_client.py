"""Gemini thought signatures survive the round trip through MAF."""

from agent_framework import ChatResponse, Content
from openai.types.chat.chat_completion import ChatCompletion
from openai.types.chat.chat_completion_chunk import ChatCompletionChunk

from travel_agent.client import (
    EXTRA_CONTENT,
    SKIP_THOUGHT_SIGNATURE,
    GeminiChatCompletionClient,
)

SIGNATURE = {"google": {"thought_signature": "c2lnbmVk"}}


def _client() -> GeminiChatCompletionClient:
    return GeminiChatCompletionClient(model="gemini-test", api_key="test-key")


def _completion() -> ChatCompletion:
    return ChatCompletion.model_validate(
        {
            "id": "c1",
            "object": "chat.completion",
            "created": 0,
            "model": "gemini-test",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call-1",
                                "type": "function",
                                "function": {"name": "get_weather", "arguments": "{}"},
                                EXTRA_CONTENT: SIGNATURE,
                            },
                            {
                                "id": "call-2",
                                "type": "function",
                                "function": {"name": "get_sights", "arguments": "{}"},
                            },
                        ],
                    },
                }
            ],
        }
    )


def test_signature_is_kept_on_the_parsed_call():
    calls = _client()._parse_tool_calls_from_openai(_completion().choices[0])

    assert calls[0].additional_properties[EXTRA_CONTENT] == SIGNATURE
    assert EXTRA_CONTENT not in calls[1].additional_properties


def test_signature_is_sent_back_with_the_call():
    call = _client()._parse_tool_calls_from_openai(_completion().choices[0])[0]

    prepared = _client()._prepare_content_for_openai(call)

    assert prepared[EXTRA_CONTENT] == SIGNATURE
    assert prepared["function"]["name"] == "get_weather"


def _chunk(tool_call: dict) -> ChatCompletionChunk:
    return ChatCompletionChunk.model_validate(
        {
            "id": "c1",
            "object": "chat.completion.chunk",
            "created": 0,
            "model": "gemini-test",
            "choices": [{"index": 0, "delta": {"tool_calls": [tool_call]}}],
        }
    )


def test_signature_on_a_later_streamed_chunk_is_kept():
    client = _client()
    chunks = [
        _chunk(
            {
                "index": 0,
                "id": "call-1",
                "type": "function",
                "function": {"name": "get_weather", "arguments": '{"city": '},
            }
        ),
        _chunk({"index": 0, "function": {"arguments": '"Rome"}'}, EXTRA_CONTENT: SIGNATURE}),
    ]

    updates = [client._parse_response_update_from_openai(chunk) for chunk in chunks]
    response = ChatResponse.from_updates(updates)
    [call] = [c for m in response.messages for c in m.contents if c.type == "function_call"]

    assert client._prepare_content_for_openai(call)[EXTRA_CONTENT] == SIGNATURE


def test_unsigned_call_gets_the_documented_placeholder():
    call = Content.from_function_call(call_id="call-3", name="handoff_to_x", arguments="{}")

    prepared = _client()._prepare_content_for_openai(call)

    assert prepared[EXTRA_CONTENT] == {"google": {"thought_signature": SKIP_THOUGHT_SIGNATURE}}


def test_tool_results_are_left_alone():
    result = Content.from_function_result(call_id="call-1", result="sunny")

    assert EXTRA_CONTENT not in _client()._prepare_content_for_openai(result)
