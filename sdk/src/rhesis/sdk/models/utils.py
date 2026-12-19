import asyncio
import logging
from typing import Type, Union

import aiohttp
import jsonschema
import requests
from pydantic import BaseModel
from tenacity import (
    before_sleep_log,
    retry,
    retry_if_exception,
    wait_exponential_jitter,
)

from rhesis.sdk.models.request_timeout import resolve_remaining_budget

logger = logging.getLogger(__name__)

RETRYABLE_STATUS_CODES = {429, 500, 502, 503, 504}


def validate_llm_response(data: dict, schema: Union[Type[BaseModel], dict]) -> dict:
    """
    Validate the response from the LLM.
    Schema should be a Pydantic model or OpenAI-wrapped JSON schema.
    """
    # Check if it's a Pydantic model class
    if isinstance(schema, type) and issubclass(schema, BaseModel):
        schema.model_validate(data)
    elif isinstance(schema, dict):
        # OpenAI format: {"type": "json_schema", "json_schema": {...}}
        jsonschema.validate(data, schema["json_schema"]["schema"])


def _is_retryable_exception(exc: BaseException) -> bool:
    """Check if exception is a transient error worth retrying.

    Retries on:
    - Connection errors and timeouts
    - HTTP 429 (rate limit), 500, 502, 503, 504 (server errors), regardless of
      whether the error comes from ``requests`` or from an LLM SDK
      (litellm/openai ``RateLimitError``, ``APIStatusError``, …), which expose
      the HTTP status via a ``status_code`` attribute rather than a ``response``,
      and ``aiohttp``'s ``ClientResponseError``, which uses ``status``.

    Does NOT retry on:
    - Client errors (400, 401, 403, 404)
    - Non-HTTP exceptions
    """
    if isinstance(exc, (requests.exceptions.ConnectionError, requests.exceptions.Timeout)):
        return True
    if isinstance(exc, requests.exceptions.HTTPError) and exc.response is not None:
        return exc.response.status_code in RETRYABLE_STATUS_CODES
    # aiohttp: the same two transient cases. A status error has `.status` (below).
    if isinstance(exc, (aiohttp.ClientConnectionError, asyncio.TimeoutError)):
        return True
    # litellm / openai errors carry `.status_code`; aiohttp uses `.status`.
    status = getattr(exc, "status_code", None) or getattr(exc, "status", None)
    return status in RETRYABLE_STATUS_CODES


_backoff = wait_exponential_jitter(initial=1, max=60, jitter=2)


def _wait(retry_state) -> float:
    """Wait as long as the error asks (a throttled call's retry-after), else back off."""
    exc = retry_state.outcome.exception() if retry_state.outcome else None
    retry_after = getattr(exc, "retry_after_seconds", None)
    seconds = retry_after() if callable(retry_after) else None
    if seconds:
        return float(min(seconds, 60))
    return _backoff(retry_state)


def _stop_retry(retry_state) -> bool:
    """Stop when the attempt limit or evaluation budget is exhausted."""
    if retry_state.attempt_number >= 4:
        return True

    remaining = resolve_remaining_budget()

    return remaining is not None and remaining <= 0


_log_before_sleep = before_sleep_log(logger, logging.WARNING)


def _before_sleep(retry_state) -> None:
    """Prevent retries whose calculated delay would exhaust the evaluation budget."""
    remaining = resolve_remaining_budget()

    if remaining is not None and retry_state.next_action.sleep >= remaining:
        retry_state.outcome.result()

    _log_before_sleep(retry_state)


llm_retry = retry(
    retry=retry_if_exception(_is_retryable_exception),
    stop=_stop_retry,  # 1 initial + 3 retries
    wait=_wait,
    before_sleep=_before_sleep,
    reraise=True,
)
