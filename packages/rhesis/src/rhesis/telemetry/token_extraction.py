"""
Provider-agnostic token usage extraction utilities.

This module provides utilities for extracting token usage information from LLM responses
across different providers and frameworks (LangChain, LlamaIndex, direct API calls, etc.).

LLM providers use different key names for the same concepts:
    - Input tokens: "input_tokens", "prompt_tokens", "prompt_token_count"
    - Output tokens: "output_tokens", "completion_tokens", "generated_tokens",
      "candidates_token_count"
    - Total tokens: "total_tokens", "total_token_count"

OpenAI includes cached prompt tokens in ``prompt_tokens``, and LangChain's
``usage_metadata`` includes them in ``input_tokens`` (its ``UsageMetadata`` contract,
reported under ``input_token_details``). OpenAI's Responses API also includes them in
``input_tokens``, under ``input_tokens_details``. When those cache details are present, input
tokens are normalized to exclude them and the cache count is returned separately.
Anthropic's own ``input_tokens`` already excludes cached tokens.

Cohere nests its counts one level down, under "billed_units" and "tokens"; those are
flattened before the lookup so a caller never has to unwrap them first.

This module handles all variations automatically, making it easy to extract tokens
regardless of the provider or framework being used. Adding a provider means adding its
key names to the lists in :func:`extract_token_usage` and nowhere else: the payload is
flattened whole, so nothing is discarded before those lists are consulted.
"""

import logging
from typing import Any, Dict, Tuple, Union

# Declared, not inferred: the backwards-compatible shim at
# rhesis.sdk.telemetry.utils.token_extraction has to forward this exact set, and a test asserts it
# does.
__all__ = ["extract_cache_tokens", "extract_token_usage", "get_first_value"]

logger = logging.getLogger(__name__)


def _safe_int(value: Any) -> int:
    """Safely convert a value to int, handling None, strings, and floats."""
    if value is None:
        return 0
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


# Every key name a provider might use, grouped by what it means. Adding a provider means
# adding its spellings here and nowhere else: the payload is flattened whole and these
# lists are the only thing consulted, for a dict key and an object attribute alike.
_INPUT_KEYS = [
    "input_tokens",
    "prompt_tokens",
    "prompt_token_count",
    "promptTokenCount",  # camelCase variant
]

# Gemini reports tool-use prompt tokens separately from prompt_token_count.
# They are billed as input and included in total_token_count.
_TOOL_USE_PROMPT_KEYS = [
    "tool_use_prompt_token_count",
    "toolUsePromptTokenCount",  # camelCase variant
]

_OUTPUT_KEYS = [
    "output_tokens",
    "completion_tokens",
    "generated_tokens",
    "candidates_token_count",
    "candidatesTokenCount",  # camelCase variant
    "completionTokenCount",  # camelCase variant
]

# Gemini reports thinking/reasoning tokens separately from candidates_token_count.
_THOUGHTS_KEYS = [
    "thoughts_token_count",
    "thoughtsTokenCount",  # camelCase variant
]

_TOTAL_KEYS = [
    "total_tokens",
    "total_token_count",
    "totalTokenCount",  # camelCase variant
]

# Prompt-cache tokens, billed at their own rates.
_CACHE_CREATION_KEYS = [
    "cache_creation_input_tokens",
    "cacheCreationInputTokens",  # camelCase variant
    "cache_creation_tokens",  # LiteLLM prompt token details
    "cache_write_tokens",  # normalized callback payload
    "cache_creation",  # LangChain input_token_details
]

# langchain-anthropic and langchain-aws split cache writes by TTL, then report cache_creation as 0.
_CACHE_CREATION_TTL_KEYS = [
    "ephemeral_5m_input_tokens",
    "ephemeral_1h_input_tokens",
]

_CACHE_READ_KEYS = [
    "cache_read_input_tokens",
    "cacheReadInputTokens",  # camelCase variant
    "cached_tokens",  # OpenAI prompt_tokens_details
    "cached_content_token_count",  # Gemini usage_metadata
    "cachedContentTokenCount",  # camelCase variant
    "cache_read_tokens",  # normalized callback payload
    "cache_read",  # LangChain input_token_details
]

_ALL_KEYS = (
    *_INPUT_KEYS,
    *_TOOL_USE_PROMPT_KEYS,
    *_OUTPUT_KEYS,
    *_THOUGHTS_KEYS,
    *_TOTAL_KEYS,
    *_CACHE_CREATION_KEYS,
    *_CACHE_READ_KEYS,
)


# Where a provider hides its counts one level down. Cohere reports both a raw and a
# billed figure; billed wins, because it is what the invoice charges and cost is what
# these numbers feed.
_NESTED_CONTAINERS = (
    "billed_units",
    "tokens",
    "usage",
    "usage_metadata",
    "token_usage",
    "prompt_tokens_details",
    "input_token_details",
    "input_tokens_details",  # OpenAI Responses API
)


def _to_plain_dict(value: Any) -> Dict:
    """Whatever a provider handed us, as a plain dict. Empty when it cannot be one."""
    if isinstance(value, dict):
        return dict(value)

    for method in ("model_dump", "dict"):
        converter = getattr(value, method, None)
        if callable(converter):
            try:
                converted = converter()
            except Exception as e:  # a model_dump that needs arguments, say
                logger.debug(f"Error converting usage object via {method}(): {e}")
                continue
            if isinstance(converted, dict):
                return converted

    attributes = getattr(value, "__dict__", None)
    if isinstance(attributes, dict):
        return dict(attributes)

    return {}


def _as_mapping(usage: Union[Dict, Any]) -> Dict:
    """Flatten a usage payload into one dict the key lookups can search.

    Converting the whole object rather than copying a list of known attribute names is
    the point. The old shape stopped at the first name it recognised and threw the rest
    away before the lookups below ever ran, so supporting a new provider meant editing
    two lists and forgetting one: that is how Anthropic's cache tokens went missing, and
    why the camelCase spellings were unreachable for anything but a dict.

    Nested containers are merged in underneath their parents, so providers that wrap
    usage more than once resolve without the caller unwrapping first, and a count at the
    top level still wins.
    """
    if usage is None:
        return {}

    flat = _to_plain_dict(usage)
    if not isinstance(usage, dict):
        # A count can live on the class, or behind a property, where neither model_dump
        # nor __dict__ finds it. Probing the same key lists covers that without a second
        # list to keep in step.
        for key in _ALL_KEYS:
            if key in flat:
                continue
            try:
                value = getattr(usage, key, None)
            except Exception as e:
                # A property or a custom __getattr__ can run arbitrary code, and the
                # default argument above only swallows AttributeError. This runs inside
                # the caller's request, so a token count is never worth raising over.
                logger.debug(f"Error reading {key} from usage object: {e}")
                continue
            if value is not None:
                flat[key] = value
    if not flat:
        return {}

    nested: Dict = {}
    pending = [flat]
    seen = {id(usage)}
    index = 0
    while index < len(pending):
        parent = pending[index]
        index += 1
        for name in _NESTED_CONTAINERS:
            child = parent.get(name)
            if (
                child is None
                or isinstance(child, (str, bytes, int, float, bool))
                or id(child) in seen
            ):
                continue
            seen.add(id(child))
            child_mapping = _to_plain_dict(child)
            # Earlier containers have priority; top-level values are merged last.
            for key, value in child_mapping.items():
                nested.setdefault(key, value)
            pending.append(child_mapping)

    # The top level wins over anything nested, and a None never displaces a real number.
    merged = {k: v for k, v in nested.items() if v is not None}
    merged.update({k: v for k, v in flat.items() if v is not None})
    return merged


def get_first_value(data: Union[Dict, Any], keys: list, default: int = 0) -> int:
    """
    Extract first non-zero value from dict or object using multiple possible keys.

    Args:
        data: Dictionary or object to search
        keys: List of keys/attributes to try in order
        default: Default value if no keys found (default: 0)

    Returns:
        First non-zero value found, or default

    Example:
        >>> data = {"completion_tokens": 42}
        >>> get_first_value(data, ["output_tokens", "completion_tokens"])
        42
    """
    if data is None:
        return default

    for key in keys:
        # Try dict access first
        if isinstance(data, dict):
            value = data.get(key)
            if value:
                return _safe_int(value)
        # Then try attribute access (for objects like UsageMetadata)
        elif hasattr(data, key):
            value = getattr(data, key, None)
            if value:
                return _safe_int(value)

    return default


def _cache_counts(usage: Dict) -> Tuple[int, int]:
    """(cache_write, cache_read) from an already flattened payload."""
    cache_write = get_first_value(usage, _CACHE_CREATION_KEYS)
    if not cache_write:
        cache_write = sum(_safe_int(usage.get(key)) for key in _CACHE_CREATION_TTL_KEYS)
    return cache_write, get_first_value(usage, _CACHE_READ_KEYS)


def extract_token_usage(usage: Union[Dict, Any]) -> Tuple[int, int, int]:
    """
    Extract (input, output, total) token counts from a usage dictionary or object.

    This function is provider-agnostic and handles all common key name variations
    used by different LLM providers (OpenAI, Anthropic, Google, Cohere, etc.).

    Supports both dict-style access and object attribute access for compatibility
    with various LangChain response formats.

    Args:
        usage: Dictionary or object containing token usage information

    Returns:
        Tuple of (uncached_input_tokens, output_tokens, total_tokens)

    Example:
        >>> # OpenAI format
        >>> usage = {"prompt_tokens": 10, "completion_tokens": 20, "total_tokens": 30}
        >>> extract_token_usage(usage)
        (10, 20, 30)

        >>> # Gemini format
        >>> usage = {"prompt_token_count": 15, "candidates_token_count": 25}
        >>> extract_token_usage(usage)
        (15, 25, 40)

        >>> # Alternative format
        >>> usage = {"input_tokens": 12, "output_tokens": 18}
        >>> extract_token_usage(usage)
        (12, 18, 30)
    """
    usage = _as_mapping(usage)

    if not usage:
        return 0, 0, 0

    # Extract input tokens (try all common key names)
    input_tokens = get_first_value(usage, _INPUT_KEYS)

    cache_creation_tokens, cache_read_tokens = _cache_counts(usage)

    # OpenAI, LiteLLM, Gemini and LangChain's usage_metadata include their cache
    # counts in the input count. Anthropic's own input_tokens does not, and has neither
    # input_token_details nor input_tokens_details.
    openai_shape = "prompt_tokens" in usage and "input_tokens" not in usage
    gemini_shape = (
        "prompt_token_count" in usage or "promptTokenCount" in usage
    ) and "input_tokens" not in usage
    cache_in_input = "input_token_details" in usage or "input_tokens_details" in usage
    if openai_shape or gemini_shape or cache_in_input:
        input_tokens = max(0, input_tokens - cache_creation_tokens - cache_read_tokens)

    # Gemini's prompt_token_count omits tool-use prompt tokens (tool results fed
    # back as input). They are part of total_token_count, so fold them into input.
    # Otherwise input is short, and a total we have to compute is short by the same
    # amount. A payload that already reports input_tokens is left alone.
    if gemini_shape:
        input_tokens += get_first_value(usage, _TOOL_USE_PROMPT_KEYS)

    # Extract output tokens (try all common key names)
    output_tokens = get_first_value(usage, _OUTPUT_KEYS)
    # Gemini reports thinking tokens separately from candidates_token_count; fold them
    # into output_tokens so output + input + cache reconciles with total_token_count.
    if not ("output_tokens" in usage or "completion_tokens" in usage):
        output_tokens += get_first_value(usage, _THOUGHTS_KEYS)

    # Extract total tokens (try all common key names)
    total_tokens = get_first_value(usage, _TOTAL_KEYS)

    # Calculate total if not explicitly provided
    counted = input_tokens or output_tokens or cache_creation_tokens or cache_read_tokens
    if not total_tokens and counted:
        total_tokens = input_tokens + output_tokens + cache_creation_tokens + cache_read_tokens

    return input_tokens, output_tokens, total_tokens


def extract_cache_tokens(usage: Union[Dict, Any]) -> Tuple[int, int]:
    """Extract (cache_write, cache_read) prompt-cache token counts.

    Separate from :func:`extract_token_usage` so its three-value return stays as it is
    for every existing caller, and reading the same payload twice is cheap.

    These are billed at their own rates: writing a cache costs more than an ordinary
    input token and reading one costs far less, so they cannot simply be added to the
    input count and priced there. A caller that records them lets the cost of a cached
    call be worked out properly instead of charged as if the cache did not exist.

    Example:
        >>> usage = {"cache_creation_input_tokens": 1000, "cache_read_input_tokens": 4000}
        >>> extract_cache_tokens(usage)
        (1000, 4000)
    """
    usage = _as_mapping(usage)
    if not usage:
        return 0, 0

    return _cache_counts(usage)
