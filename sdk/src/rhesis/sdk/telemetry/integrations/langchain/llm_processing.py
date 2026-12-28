"""LLM response processing utilities for LangChain callback handler.

This module handles the complex task of extracting token usage and completion
content from LangChain LLM responses. Different providers return tokens in
different locations and formats, so this module provides multiple fallback
strategies.
"""

import logging
from typing import Any, Dict, Iterator, List

from opentelemetry import trace

from rhesis.sdk.telemetry.content_capture import content_capture_enabled
from rhesis.telemetry.attributes import AIAttributes, AIEvents
from rhesis.telemetry.token_extraction import extract_cache_tokens, extract_token_usage

from .extractors import (
    MAX_CONTENT_LENGTH,
    extract_model_name,
    extract_provider,
    tool_call_names,
)

logger = logging.getLogger(__name__)


def set_llm_attributes(span: trace.Span, serialized: Dict, kwargs: Dict, request_type: str) -> None:
    """Set common LLM span attributes (operation type, model, provider)."""
    span.set_attribute(AIAttributes.OPERATION_TYPE, AIAttributes.OPERATION_LLM_INVOKE)
    span.set_attribute(AIAttributes.MODEL_NAME, extract_model_name(serialized, kwargs))
    span.set_attribute(AIAttributes.LLM_REQUEST_TYPE, request_type)

    provider = extract_provider(serialized, kwargs)
    if provider:
        span.set_attribute(AIAttributes.MODEL_PROVIDER, provider)


def add_chat_prompt_event(span: trace.Span, messages: List[List[Any]]) -> None:
    """Add one prompt event per message in the first chat generation.

    Emitting only the first message would record the system prompt and lose the
    user's actual question, which is the part worth reading back.
    """
    if not messages or not messages[0] or not content_capture_enabled():
        return

    for message in messages[0]:
        content = str(getattr(message, "content", ""))[:MAX_CONTENT_LENGTH]
        role = getattr(message, "type", None) or "user"
        span.add_event(
            AIEvents.PROMPT,
            {AIAttributes.PROMPT_ROLE: role, AIAttributes.PROMPT_CONTENT: content},
        )


def extract_and_set_tokens(span: trace.Span, response: Any) -> None:
    """Extract token usage from LLM response and set span attributes.

    This function tries multiple sources to extract token counts, as different
    providers store this information in different locations:

    1. llm_output.token_usage (OpenAI, most common)
    2. llm_output.usage (Anthropic format)
    3. response.usage (direct usage attribute)
    4. message.usage_metadata (LangChain v0.1+ / newer providers)
    5. message.response_metadata.token_usage (some providers)
    6. generation.usage_metadata (fallback)
    7. generation_info (various providers)

    Also extracts completion content and tool calls from the response.
    """
    input_tokens, output_tokens, total_tokens = 0, 0, 0
    token_source = None  # Track where we got tokens from for debugging

    # Source 1: llm_output.token_usage (OpenAI, most common)
    if hasattr(response, "llm_output") and response.llm_output:
        usage = response.llm_output.get("token_usage", {})
        if usage:
            input_tokens, output_tokens, total_tokens = extract_token_usage(usage)
            if total_tokens:
                token_source = "llm_output.token_usage"
                logger.debug(
                    f"📊 Tokens from llm_output.token_usage: "
                    f"in={input_tokens}, out={output_tokens}, total={total_tokens}"
                )

        # Source 2: llm_output.usage (Anthropic format)
        if not total_tokens:
            usage = response.llm_output.get("usage", {})
            if usage:
                input_tokens, output_tokens, total_tokens = extract_token_usage(usage)
                if total_tokens:
                    token_source = "llm_output.usage"
                    logger.debug(
                        f"📊 Tokens from llm_output.usage: "
                        f"in={input_tokens}, out={output_tokens}, total={total_tokens}"
                    )

    # Source 3: response.usage (direct usage attribute)
    if not total_tokens and hasattr(response, "usage") and response.usage:
        input_tokens, output_tokens, total_tokens = extract_token_usage(response.usage)
        if total_tokens:
            token_source = "response.usage"
            logger.debug(
                f"📊 Tokens from response.usage: "
                f"in={input_tokens}, out={output_tokens}, total={total_tokens}"
            )

    # Process generations for completion content and additional token sources
    if hasattr(response, "generations") and response.generations:
        tokens_result = _process_generations(
            span, response.generations, input_tokens, output_tokens, total_tokens, token_source
        )
        input_tokens, output_tokens, total_tokens, token_source = tokens_result

    # Set token attributes
    _set_token_attributes(span, input_tokens, output_tokens, total_tokens, token_source, response)


def _process_generations(
    span: trace.Span,
    generations: List,
    input_tokens: int,
    output_tokens: int,
    total_tokens: int,
    token_source: str | None,
) -> tuple[int, int, int, str | None]:
    """Process generations to extract completion content and tokens."""
    if not generations or not generations[0]:
        return input_tokens, output_tokens, total_tokens, token_source

    gen = generations[0][0]

    # Extract completion content
    completion_content = ""
    tool_calls_extracted = []

    # Get content from gen.text first (if available)
    if hasattr(gen, "text") and gen.text:
        completion_content = gen.text

    # Always check message for content (fallback), tool calls, and tokens
    if hasattr(gen, "message"):
        msg = gen.message

        # Get text content if we don't have it yet
        if not completion_content and hasattr(msg, "content") and msg.content:
            completion_content = str(msg.content)

        # Extract tool calls
        tool_calls_extracted = _extract_tool_calls(msg)

        # Try to get tokens from message (works for Gemini and many providers)
        if not total_tokens:
            tokens = _extract_tokens_from_message(msg)
            if tokens[2]:  # total_tokens
                input_tokens, output_tokens, total_tokens = tokens[:3]
                token_source = tokens[3]

    # Build completion content
    if not completion_content and tool_calls_extracted:
        completion_content = f"[Tool calls: {', '.join(tool_calls_extracted)}]"

    # Add the completion event, with a placeholder when there is no text. Skipped when
    # content capture is off.
    if content_capture_enabled():
        content = completion_content[:MAX_CONTENT_LENGTH] if completion_content else "[No content]"
        span.add_event(
            AIEvents.COMPLETION,
            {AIAttributes.COMPLETION_CONTENT: content},
        )

    # Source 6: generation.usage_metadata (fallback)
    if not total_tokens and hasattr(gen, "usage_metadata"):
        usage = getattr(gen, "usage_metadata", None)
        if usage:
            tokens = _extract_from_usage_object(usage)
            if tokens[2]:
                input_tokens, output_tokens, total_tokens = tokens
                token_source = "generation.usage_metadata"
                logger.debug(
                    f"📊 Tokens from generation.usage_metadata: "
                    f"in={input_tokens}, out={output_tokens}, total={total_tokens}"
                )

    # Source 7: generation_info (various providers)
    if hasattr(gen, "generation_info") and gen.generation_info:
        info = gen.generation_info
        if finish := info.get("finish_reason"):
            span.set_attribute(AIAttributes.LLM_FINISH_REASON, finish)

        if not total_tokens:
            tokens = _extract_tokens_from_generation_info(info)
            if tokens[2]:
                input_tokens, output_tokens, total_tokens = tokens[:3]
                token_source = tokens[3]

    return input_tokens, output_tokens, total_tokens, token_source


def _extract_tool_calls(msg: Any) -> List[str]:
    """Extract tool call names from a message."""
    tool_calls_extracted = []

    # Location 1: msg.tool_calls (standard LangChain)
    if getattr(msg, "tool_calls", None):
        tool_calls_extracted.extend(tool_call_names(msg.tool_calls))

    # Location 2: additional_kwargs.tool_calls (some providers)
    if not tool_calls_extracted:
        additional = getattr(msg, "additional_kwargs", {}) or {}
        if "tool_calls" in additional:
            for tc in additional["tool_calls"]:
                if isinstance(tc, dict):
                    func = tc.get("function", tc)
                    tool_calls_extracted.append(func.get("name", "unknown"))

    # Location 3: additional_kwargs.function_call (older format)
    if not tool_calls_extracted:
        additional = getattr(msg, "additional_kwargs", {}) or {}
        if "function_call" in additional:
            fc = additional["function_call"]
            tool_calls_extracted.append(fc.get("name", "unknown"))

    return tool_calls_extracted


def _extract_tokens_from_message(msg: Any) -> tuple[int, int, int, str | None]:
    """Extract tokens from message metadata."""
    input_tokens, output_tokens, total_tokens = 0, 0, 0
    token_source = None

    # Source 4: message.usage_metadata (LangChain v0.1+ / newer providers)
    usage = getattr(msg, "usage_metadata", None)
    if usage:
        tokens = _extract_from_usage_object(usage)
        if tokens[2]:
            input_tokens, output_tokens, total_tokens = tokens
            token_source = "message.usage_metadata"
            logger.debug(
                f"📊 Tokens from message.usage_metadata: "
                f"in={input_tokens}, out={output_tokens}, total={total_tokens}"
            )

    # Source 5: message.response_metadata.token_usage (some providers)
    if not total_tokens:
        response_meta = getattr(msg, "response_metadata", {}) or {}
        if isinstance(response_meta, dict):
            usage = response_meta.get("token_usage", {})
            if usage:
                input_tokens, output_tokens, total_tokens = extract_token_usage(usage)
                if total_tokens:
                    token_source = "message.response_metadata.token_usage"
                    logger.debug(
                        f"📊 Tokens from response_metadata.token_usage: "
                        f"in={input_tokens}, out={output_tokens}, total={total_tokens}"
                    )

    return input_tokens, output_tokens, total_tokens, token_source


def _extract_from_usage_object(usage: Any) -> tuple[int, int, int]:
    """Extract tokens from a usage object (dict or object)."""
    return extract_token_usage(usage)


def _extract_tokens_from_generation_info(info: Dict) -> tuple[int, int, int, str | None]:
    """Extract tokens from generation_info dict."""
    input_tokens, output_tokens, total_tokens = 0, 0, 0
    token_source = None

    for key in ["usage_metadata", "token_usage", "usage"]:
        usage = info.get(key, {})
        if usage:
            input_tokens, output_tokens, total_tokens = extract_token_usage(usage)
            if total_tokens:
                token_source = f"generation_info.{key}"
                logger.debug(
                    f"📊 Tokens from generation_info.{key}: "
                    f"in={input_tokens}, out={output_tokens}, total={total_tokens}"
                )
                break

    return input_tokens, output_tokens, total_tokens, token_source


def _usage_payloads(response: Any) -> Iterator[Any]:
    """Every place this response might carry a usage payload, in priority order.

    The token walk above reads these one at a time, stopping at the first that yields a
    count, and keeps only the numbers. Cache tokens need the payload itself, so they are
    read here rather than threaded back through seven call sites.
    """
    llm_output = getattr(response, "llm_output", None)
    if isinstance(llm_output, dict):
        yield llm_output.get("token_usage")
        yield llm_output.get("usage")

    yield getattr(response, "usage", None)

    generations = getattr(response, "generations", None)
    if not generations or not generations[0]:
        return

    generation = generations[0][0]
    message = getattr(generation, "message", None)
    if message is not None:
        yield getattr(message, "usage_metadata", None)
        metadata = getattr(message, "response_metadata", None)
        if isinstance(metadata, dict):
            yield metadata.get("token_usage")

    yield getattr(generation, "usage_metadata", None)

    info = getattr(generation, "generation_info", None)
    if isinstance(info, dict):
        for key in ("usage_metadata", "token_usage", "usage"):
            yield info.get(key)


def _set_cache_token_attributes(span: trace.Span, response: Any) -> None:
    """Record cached prompt tokens, where the provider reported any.

    Anthropic bills a cache write above the input rate and a cache read far below it,
    so these cannot be folded into the input count and priced there. Recorded apart,
    they let the backend price a cached call for what it actually cost. Without them a
    call reporting 5070 tokens was charged as if it had used 70.
    """
    for payload in _usage_payloads(response):
        if not payload:
            continue
        cache_write, cache_read = extract_cache_tokens(payload)
        if cache_write or cache_read:
            if cache_write:
                span.set_attribute(AIAttributes.LLM_TOKENS_CACHE_WRITE, cache_write)
            if cache_read:
                span.set_attribute(AIAttributes.LLM_TOKENS_CACHE_READ, cache_read)
            return


def _set_token_attributes(
    span: trace.Span,
    input_tokens: int,
    output_tokens: int,
    total_tokens: int,
    token_source: str | None,
    response: Any,
) -> None:
    """Set token attributes on span or log warning if not found."""
    if input_tokens or output_tokens or total_tokens:
        span.set_attribute(AIAttributes.LLM_TOKENS_INPUT, input_tokens)
        span.set_attribute(AIAttributes.LLM_TOKENS_OUTPUT, output_tokens)
        span.set_attribute(
            AIAttributes.LLM_TOKENS_TOTAL, total_tokens or (input_tokens + output_tokens)
        )
        _set_cache_token_attributes(span, response)
        logger.debug(
            f"Set token attributes from {token_source}: "
            f"input={input_tokens}, output={output_tokens}, "
            f"total={total_tokens or (input_tokens + output_tokens)}"
        )
    else:
        # Absent token counts are normal for streaming responses and for
        # providers that do not report usage, so this stays off the hot path.
        logger.debug(
            f"Could not extract tokens from LLM response. "
            f"Response type: {type(response).__name__}, "
            f"Has llm_output: {hasattr(response, 'llm_output')}, "
            f"Has generations: {hasattr(response, 'generations')}, "
            f"Has usage: {hasattr(response, 'usage')}"
        )
        # Log available keys for debugging
        if hasattr(response, "llm_output") and response.llm_output:
            logger.debug(f"   llm_output keys: {list(response.llm_output.keys())}")
        if hasattr(response, "generations") and response.generations and response.generations[0]:
            gen = response.generations[0][0]
            if hasattr(gen, "message"):
                msg = gen.message
                logger.debug(
                    f"   message attrs: usage_metadata={hasattr(msg, 'usage_metadata')}, "
                    f"response_metadata={hasattr(msg, 'response_metadata')}"
                )
