"""Global AI framework auto-instrumentation."""

import logging
from typing import List

logger = logging.getLogger(__name__)

_instrumented_frameworks = []


def auto_instrument(*frameworks: str) -> List[str]:
    """
    Automatically instrument AI framework operations.

    Traces LangChain chains, LLM calls, tools, etc. with zero configuration.
    Only instruments AI operations (not every function).

    Args:
        *frameworks: Specific frameworks. Recognized values:
                     ``"langchain"``, ``"langgraph"``, ``"autogen"``,
                     ``"pydantic_ai"``, ``"agent_framework"`` (alias:
                     ``"maf"``, for Microsoft Agent Framework),
                     ``"google_adk"`` (alias: ``"adk"``, for the Google
                     Agent Development Kit), ``"haystack"``,
                     ``"openai"`` (direct OpenAI SDK calls), and
                     ``"openai_agents"`` (OpenAI Agents SDK).
                     If empty, auto-detects all installed frameworks.

    Returns:
        List of successfully instrumented frameworks. Empty without a RhesisClient and without
        RHESIS_API_KEY, when nothing is recorded.

    Examples:
        # Auto-detect and instrument (most common)
        from rhesis.sdk.telemetry import auto_instrument
        auto_instrument()

        # Now all LangChain operations are traced
        from langchain.chains import LLMChain
        chain = LLMChain(...)
        result = chain.run("query")  # Automatically traced!

        # Instrument specific framework only
        auto_instrument("langchain")

        # Microsoft Agent Framework
        auto_instrument("agent_framework")  # or "maf"

        # Google ADK
        auto_instrument("google_adk")  # or "adk"

        # Haystack. Set HAYSTACK_CONTENT_TRACING_ENABLED=true before importing
        # haystack, or spans carry no prompts or completions.
        auto_instrument("haystack")

        # OpenAI SDK: client.chat.completions.create(), sync, async and streamed
        auto_instrument("openai")

        # OpenAI Agents SDK
        auto_instrument("openai_agents")
    """
    from rhesis.sdk.decorators._state import instrumentation_client
    from rhesis.sdk.telemetry.integrations import get_all_integrations

    if instrumentation_client() is None:
        return []

    available = get_all_integrations()

    if not frameworks:
        # Auto-detect: try every distinct integration once. The dict can
        # contain aliases pointing at the same instance, so deduplicate by
        # identity to avoid enabling the same integration twice.
        to_instrument = list({id(v): v for v in available.values()}.values())
        logger.info("Auto-detecting AI frameworks...")
    else:
        # Explicit: resolve names through aliases, dedupe identical integrations.
        seen: dict[int, object] = {}
        for name in frameworks:
            integration = available.get(name)
            if integration is not None:
                seen.setdefault(id(integration), integration)
        to_instrument = list(seen.values())

        # Warn about unknown frameworks
        unknown = set(frameworks) - set(available.keys())
        if unknown:
            logger.warning(f"Unknown frameworks: {', '.join(unknown)}")

    global _instrumented_frameworks
    instrumented = []

    for integration in to_instrument:
        if integration.enable():  # type: ignore[attr-defined]
            instrumented.append(integration.framework_name)  # type: ignore[attr-defined]
            # Guard the bookkeeping list against repeated ``auto_instrument``
            # calls (app reload, hot-reload, second call from a notebook).
            # Each integration is a singleton, so identity-aware membership
            # (``in``) is sufficient. Without this guard a single integration
            # could appear N times after N calls and ``disable_auto_instrument``
            # would invoke ``disable()`` on it N times (today a no-op thanks
            # to the ``not self._enabled`` early return, but bookkeeping debt).
            if integration not in _instrumented_frameworks:
                _instrumented_frameworks.append(integration)

    if instrumented:
        logger.info(f"Instrumented: {', '.join(instrumented)}")
    else:
        logger.info("No AI frameworks detected")

    return instrumented


def disable_auto_instrument():
    """Disable all auto-instrumentation."""
    global _instrumented_frameworks
    for integration in _instrumented_frameworks:
        integration.disable()
    _instrumented_frameworks = []
    logger.info("Auto-instrumentation disabled")
