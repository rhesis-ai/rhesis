import asyncio
import json
import logging
import os
import time
from typing import Any, Dict, List, Optional, Type, Union

import aiohttp
from pydantic import BaseModel

from rhesis.errors import RebuiltFromInitArgs
from rhesis.sdk.async_utils import run_sync
from rhesis.sdk.clients import APIClient
from rhesis.sdk.config import DEFAULT_LLM_TIMEOUT
from rhesis.sdk.models.base import BaseEmbedder, BaseLLM, ModelCallRefused, ModelCallThrottled
from rhesis.sdk.models.defaults import (
    DEFAULT_EMBEDDING_MODELS,
    DEFAULT_LANGUAGE_MODELS,
    model_name_from_id,
)
from rhesis.sdk.models.providers._api_key import resolve_api_key
from rhesis.sdk.models.request_timeout import resolve_request_timeout

logger = logging.getLogger(__name__)

DEFAULT_MODEL = DEFAULT_LANGUAGE_MODELS["rhesis"]
DEFAULT_LANGUAGE_MODEL_NAME = model_name_from_id(DEFAULT_MODEL)
DEFAULT_EMBEDDING_MODEL_NAME = model_name_from_id(DEFAULT_EMBEDDING_MODELS["rhesis"])
API_ENDPOINT = "services/generate/content"
DEFAULT_REQUEST_TIMEOUT = DEFAULT_LLM_TIMEOUT  # 5 minutes

# Response header carrying the token usage for a `services/generate/content`
# call, as a JSON object using the field names of `BaseLLM`'s TokenUsage.
# Usage travels out-of-band because that endpoint's body contract is bare
# content (a str, or a schema-validated dict) with no envelope to put a
# sibling `usage` field in, the way an OpenAI-compatible response would.
# Defined here, next to API_ENDPOINT, because this module owns the client
# half of that wire contract; the server half imports this same constant
# (see `rhesis.backend.app.routers.services.generate_content_endpoint`).
USAGE_HEADER = "X-Rhesis-Usage"


#: The ``error`` code the platform returns when a call is refused, mapped to
#: :class:`PlatformRefusedCall` so it isn't retried and its message reaches the user.
REFUSED_ERROR_CODES = {
    "hosted_model_at_capacity",
    "hosted_model_org_daily_limit",
    "hosted_model_request_too_large",
}
#: The ``error`` code of a per-minute refusal, which clears within a minute.
THROTTLED_ERROR_CODES = {"hosted_model_throughput_limit"}


class PlatformRefusedCall(RebuiltFromInitArgs, ModelCallRefused):
    """The platform refused to run the model, e.g. its daily capacity is used up.

    Carries the platform's ``error`` code and HTTP status (as ``http_status``: a
    ``status_code`` would make ``llm_retry`` retry it).
    """

    def __init__(self, message: str, error_code: str, http_status: int) -> None:
        super().__init__(message)
        self.error_code = error_code
        self.http_status = http_status
        self.resets_daily = http_status == 503


class PlatformThrottledCall(RebuiltFromInitArgs, ModelCallThrottled):
    """The platform asked to retry shortly: a per-minute limit was reached."""

    def __init__(self, message: str, retry_after: Optional[int]) -> None:
        super().__init__(message)
        self._retry_after = retry_after

    def retry_after_seconds(self) -> Optional[int]:
        return self._retry_after


def _raise_if_platform_refused(status: int, body: str, retry_after: Optional[str] = None) -> None:
    if status not in (413, 429, 503):
        return
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, TypeError):
        return
    if not isinstance(payload, dict):
        return
    if status == 429 and payload.get("error") in THROTTLED_ERROR_CODES:
        seconds = int(retry_after) if (retry_after or "").isdigit() else None
        raise PlatformThrottledCall(payload.get("message") or payload["error"], seconds)
    if payload.get("error") in REFUSED_ERROR_CODES:
        raise PlatformRefusedCall(
            payload.get("message") or payload["error"], payload["error"], status
        )


class RhesisLLM(BaseLLM):
    """Service for interacting with the LLM API endpoints."""

    def __init__(
        self,
        model_name: str = DEFAULT_LANGUAGE_MODEL_NAME,
        api_key=None,
        base_url=None,
        timeout: Optional[float] = None,
        **kwargs,
    ) -> None:
        """
        RhesisLLMService: Rhesis LLM Provider

        This class provides an interface to the Rhesis family of large language models via
        the Rhesis API.

        Args:
            model_name (str): The name of the Rhesis model to use (default: "rhesis-llm-v1").
            api_key (str, optional): API key for Rhesis. If not provided, will use RHESIS_API_KEY
                from environment.
            base_url (str, optional): Base URL for the Rhesis API. If not provided, will use
            RHESIS_BASE_URL from environment.
            timeout (Optional[float]): Per-request timeout in seconds.
                Defaults to DEFAULT_REQUEST_TIMEOUT.
            **kwargs: Additional parameters passed to the underlying client.

        Usage:
            >>> llm = RhesisLLM(model_name="rhesis-llm-v1")
            >>> result = llm.generate("Tell me a joke.")
            >>> print(result)

        If a Pydantic schema is provided to `generate`, the response will be validated and returned
        as a dict.

        Raises:
            ValueError: If the API key is not set.
        """
        self.api_key = resolve_api_key(api_key, "RHESIS_API_KEY")
        self.base_url = base_url or os.getenv("RHESIS_BASE_URL")

        self.timeout = timeout if timeout is not None else DEFAULT_REQUEST_TIMEOUT
        super().__init__(model_name, **kwargs)

    def load_model(self) -> Any:
        self.client = APIClient(api_key=self.api_key, base_url=self.base_url)
        self.headers = {
            "Authorization": f"Bearer {self.client.api_key}",
            "Content-Type": "application/json",
        }
        return self

    async def a_generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        schema: Optional[Union[Type[BaseModel], dict]] = None,
        **kwargs: Any,
    ) -> Any:
        """Run an async chat completion using the API, and return the response.

        Called directly via ``await model.a_generate(...)`` or indirectly
        through ``model.generate(...)`` which bridges via ``run_sync()``.
        """
        if schema and not isinstance(schema, dict):
            schema = {
                "type": "json_schema",
                "json_schema": {
                    "name": schema.__name__,
                    "schema": schema.model_json_schema(),
                    "strict": True,
                },
            }

        combined_prompt = prompt
        if system_prompt:
            combined_prompt = f"{system_prompt}\n\n{prompt}"

        return await self.create_completion(
            prompt=combined_prompt,
            schema=schema,
            **kwargs,
        )

    def generate_batch(
        self,
        prompts: List[str],
        system_prompt: Optional[str] = None,
        schema: Optional[Union[Type[BaseModel], dict]] = None,
        **kwargs: Any,
    ) -> List[Any]:
        """Run concurrent batch chat completions and return the responses.

        A single aiohttp.ClientSession is shared across all concurrent
        requests so that connections are pooled instead of opening N
        independent sessions.
        """

        async def _batch():
            timeout = aiohttp.ClientTimeout(total=self.timeout)
            async with aiohttp.ClientSession(timeout=timeout) as session:
                return await asyncio.gather(
                    *[
                        self.a_generate(
                            p,
                            system_prompt=system_prompt,
                            schema=schema,
                            _session=session,
                            **kwargs,
                        )
                        for p in prompts
                    ]
                )

        return run_sync(_batch())

    async def create_completion(
        self,
        prompt: str,
        temperature: Optional[float] = None,
        max_tokens: Optional[int] = None,
        schema: Optional[str] = None,
        **kwargs: Any,
    ) -> Dict[str, Any]:
        """Create a chat completion using the API.

        Args:
            prompt: Combined prompt text (system + user prompt)
            temperature: Sampling temperature. Unset, the model's default.
            max_tokens: Maximum tokens to generate. Unset, the model's default.
            schema: Optional schema for structured output
            **kwargs: Additional parameters to pass to the API.
                The private ``_session`` key, if present, supplies a
                shared :class:`aiohttp.ClientSession` (used by
                ``generate_batch`` for connection pooling).

        Returns:
            Dict[str, Any]: The raw response from the API

        Raises:
            aiohttp.ClientResponseError: If the API request fails
        """
        _session: Optional[aiohttp.ClientSession] = kwargs.pop("_session", None)

        timeout = aiohttp.ClientTimeout(
            total=resolve_request_timeout(kwargs.pop("timeout", self.timeout))
        )

        request_data = {
            "prompt": prompt,
            "schema": schema,
            **kwargs,
        }
        if temperature is not None:
            request_data["temperature"] = temperature
        if max_tokens is not None:
            request_data["max_output_tokens"] = max_tokens

        url = self.client.get_url(API_ENDPOINT)

        logger.debug(
            "[RhesisLLM] POST %s | model=%s | prompt_chars=%d | max_tokens=%s",
            url,
            self.model_name,
            len(prompt),
            max_tokens,
        )

        request_start = time.time()

        async def _do_request(
            session: aiohttp.ClientSession,
        ) -> Dict[str, Any]:
            async with session.post(
                url, headers=self.headers, json=request_data, timeout=timeout
            ) as response:
                request_elapsed = time.time() - request_start

                if response.status >= 400:
                    body = await response.text()
                    logger.error(
                        "[RhesisLLM] HTTP %s after %.1fs — %s",
                        response.status,
                        request_elapsed,
                        body,
                    )
                    _raise_if_platform_refused(
                        response.status, body, response.headers.get("Retry-After")
                    )
                    response.raise_for_status()

                logger.debug(
                    "[RhesisLLM] HTTP 200 in %.1fs",
                    request_elapsed,
                )

                # This deployment is acting as a relay: the platform side ran
                # the model and reported what it cost via USAGE_HEADER, so
                # the calling org's own counter reflects the call too.
                # Emitted here rather than in a_generate() because this is
                # the one place with access to the raw response headers.
                usage_header = response.headers.get(USAGE_HEADER)
                if usage_header:
                    try:
                        self._emit_usage(json.loads(usage_header))
                    except (json.JSONDecodeError, TypeError):
                        logger.warning("[RhesisLLM] Malformed %s header, ignoring", USAGE_HEADER)

                result: Dict[str, Any] = await response.json()
                return result

        if _session is not None:
            return await _do_request(_session)

        async with aiohttp.ClientSession(timeout=timeout) as session:
            return await _do_request(session)


class RhesisEmbedder(BaseEmbedder):
    """Rhesis embedding model for generating text embeddings.

    This embedder uses the Rhesis API to generate embeddings for text inputs.
    It requires a valid RHESIS_API_KEY environment variable or API key passed directly.
    """

    PROVIDER = "rhesis"

    def __init__(
        self,
        model_name: str = DEFAULT_EMBEDDING_MODEL_NAME,
        api_key=None,
        base_url=None,
        timeout: Optional[float] = None,
        **kwargs,
    ):
        """Initialize the Rhesis embedder.

        Args:
            model_name: Name of the embedding model to use (default: from canonical defaults)
            api_key: API key for Rhesis. If not provided, will use RHESIS_API_KEY from environment.
            base_url: Base URL for the Rhesis API. If not provided, will use RHESIS_BASE_URL
                from environment.
            timeout (Optional[float]): Per-request timeout in seconds.
                Defaults to DEFAULT_REQUEST_TIMEOUT.
            **kwargs: Additional parameters passed to the underlying client.

        Raises:
            ValueError: If the API key is not set.
        """
        super().__init__(model_name, **kwargs)
        self.api_key = resolve_api_key(api_key, "RHESIS_API_KEY")
        self.timeout = timeout if timeout is not None else DEFAULT_REQUEST_TIMEOUT
        self.base_url = base_url or os.getenv("RHESIS_BASE_URL")

        self.client = APIClient(api_key=self.api_key, base_url=self.base_url)
        self.headers = {
            "Authorization": f"Bearer {self.client.api_key}",
            "Content-Type": "application/json",
        }

    async def a_generate(self, text: str, **kwargs: Any) -> List[float]:
        """Generate embedding for a single text via async HTTP."""
        url = self.client.get_url("services/generate/embedding")
        try:
            timeout = aiohttp.ClientTimeout(
                total=resolve_request_timeout(kwargs.pop("timeout", self.timeout))
            )
            async with aiohttp.ClientSession(timeout=timeout) as session:
                async with session.post(url, headers=self.headers, json={"text": text}) as response:
                    if response.status >= 400:
                        body = await response.text()
                        logger.error(
                            "Embedding request failed: HTTP %s — %s",
                            response.status,
                            body,
                        )
                        _raise_if_platform_refused(
                            response.status, body, response.headers.get("Retry-After")
                        )
                        response.raise_for_status()
                    result: List[float] = await response.json()
                    return result
        except aiohttp.ClientResponseError as e:
            logger.error("Error generating embedding: %s", e, exc_info=True)
            raise

    def generate_batch(self, texts: List[str], **kwargs: Any) -> List[List[float]]:
        """Generate embeddings for multiple texts.

        Note: Currently implemented as sequential calls. Future versions may support
        true batch processing.

        Args:
            texts: List of input texts to embed.
            **kwargs: Additional parameters (unused for Rhesis).

        Returns:
            A list of embedding vectors, one for each input text.

        Raises:
            aiohttp.ClientResponseError: If any API request fails.
        """
        return [self.generate(text, **kwargs) for text in texts]
