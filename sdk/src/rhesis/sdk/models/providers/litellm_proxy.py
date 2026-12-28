import json
import logging
import os
from typing import Any, Dict, List, Optional, Tuple, Type, Union

import aiohttp
import requests
from pydantic import BaseModel

from rhesis.sdk._extras import requires_full_sdk

with requires_full_sdk("The LiteLLM proxy model provider"):
    from litellm.llms.base_llm.base_utils import type_to_response_format_param

from rhesis.sdk.config import DEFAULT_LLM_TIMEOUT
from rhesis.sdk.errors import NO_MODEL_NAME_PROVIDED
from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.models.providers.litellm import _extract_message_content
from rhesis.sdk.models.request_timeout import resolve_request_timeout
from rhesis.sdk.models.utils import validate_llm_response

logger = logging.getLogger(__name__)

DEFAULT_API_BASE = "http://localhost:4000"
DEFAULT_REQUEST_TIMEOUT = DEFAULT_LLM_TIMEOUT


class LiteLLMProxy(BaseLLM):
    """LLM provider that sends OpenAI-compatible requests to a LiteLLM Proxy server.

    Unlike the LiteLLM provider (which uses the litellm Python library directly),
    this provider makes raw HTTP requests to a running LiteLLM Proxy instance
    that exposes an OpenAI-compatible /chat/completions endpoint.

    Args:
        model_name: The model name as configured in the proxy (e.g. "gemini").
        api_base: Base URL of the LiteLLM Proxy server.
            Defaults to LITELLM_PROXY_BASE_URL env var or http://localhost:4000.
        api_key: Optional API key for the proxy.
            Defaults to LITELLM_PROXY_API_KEY env var.
        timeout: Per-request timeout in seconds. A ``timeout`` passed to a
            ``generate`` call takes precedence.

    Usage:
        >>> llm = LiteLLMProxy(model_name="gemini")
        >>> result = llm.generate(
        ...     prompt="what is your name?",
        ...     system_prompt="You are an LLM Arkadiusz Kwasigroch",
        ... )
        >>> print(result)
    """

    PROVIDER = "litellm_proxy"

    def __init__(
        self,
        model_name: str,
        api_base: Optional[str] = None,
        api_key: Optional[str] = None,
        timeout: Optional[float] = None,
        **kwargs,
    ):
        if not model_name or not isinstance(model_name, str) or model_name.strip() == "":
            raise ValueError(NO_MODEL_NAME_PROVIDED)

        self.api_base = api_base or os.getenv("LITELLM_PROXY_BASE_URL") or DEFAULT_API_BASE
        self.api_key = api_key or os.getenv("LITELLM_PROXY_API_KEY")
        self.timeout = timeout if timeout is not None else DEFAULT_REQUEST_TIMEOUT
        super().__init__(model_name, **kwargs)

    def load_model(self) -> None:
        """The proxy handles model loading, so no local loading is needed."""
        pass

    def _build_headers(self) -> Dict[str, str]:
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def _request(
        self,
        prompt: str,
        system_prompt: Optional[str],
        schema: Optional[Union[Type[BaseModel], dict]],
        kwargs: Dict[str, Any],
    ) -> Tuple[str, Dict[str, Any], float]:
        """The ``(url, payload, timeout)`` of one chat completion request."""
        messages: List[Dict[str, str]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        messages.append({"role": "user", "content": prompt})

        # Pop the request timeout before building the payload so it configures the
        # HTTP call rather than leaking into the JSON body sent to the proxy.
        timeout = resolve_request_timeout(kwargs.pop("timeout", self.timeout))

        payload: Dict[str, Any] = {
            "model": self.model_name,
            "messages": messages,
            **kwargs,
        }

        if schema:
            if isinstance(schema, type) and issubclass(schema, BaseModel):
                # Use LiteLLM's helper so the emitted JSON schema satisfies
                # OpenAI/Azure strict mode (e.g. additionalProperties: false on
                # every object node, including nested $defs).
                payload["response_format"] = type_to_response_format_param(response_format=schema)
            elif isinstance(schema, dict):
                payload["response_format"] = schema

        url = f"{self.api_base.rstrip('/')}/chat/completions"

        logger.debug(
            "[LiteLLMProxy] POST %s | model=%s | prompt_chars=%d",
            url,
            self.model_name,
            len(prompt),
        )
        return url, payload, timeout

    def _content(
        self, data: Dict[str, Any], schema: Optional[Union[Type[BaseModel], dict]]
    ) -> Union[str, dict]:
        # The proxy speaks OpenAI's response shape, so `usage` is right here
        # alongside the content. `generate_batch` loops over `generate`, so
        # emitting here covers the batch path too.
        self._emit_usage(data.get("usage"))
        choices = data.get("choices")
        if not choices:
            raise ValueError(f"Model {self.model_name!r} returned no choices in response")
        content = _extract_message_content(choices[0]["message"], has_schema=bool(schema))

        if schema:
            content = json.loads(content)
            validate_llm_response(content, schema)

        return content

    def generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        schema: Optional[Union[Type[BaseModel], dict]] = None,
        *args,
        **kwargs,
    ) -> Union[str, dict]:
        """Run a chat completion via the LiteLLM Proxy.

        Args:
            prompt: The user prompt.
            system_prompt: Optional system prompt.
            schema: Either a Pydantic model or OpenAI-wrapped JSON schema dict
                for structured output validation.

        Returns:
            str or dict: Raw text if no schema, validated dict if schema provided.

        Raises:
            requests.exceptions.HTTPError: If the proxy returns a non-2xx status.
        """
        url, payload, timeout = self._request(prompt, system_prompt, schema, kwargs)
        response = requests.post(url, headers=self._build_headers(), json=payload, timeout=timeout)
        response.raise_for_status()
        return self._content(response.json(), schema)

    async def a_generate(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        schema: Optional[Union[Type[BaseModel], dict]] = None,
        *args,
        **kwargs,
    ) -> Union[str, dict]:
        """Async version of :meth:`generate`, on an async HTTP client.

        It used to run ``generate`` through ``asyncio.to_thread``, so every
        concurrent call held a thread of the event loop's default pool for the
        whole request: a process made at most that many calls at once
        (``min(32, os.cpu_count() + 4)``, 14 on a 10-core host), however many
        evaluations were waiting.

        Raises:
            aiohttp.ClientResponseError: If the proxy returns a non-2xx status.
        """
        url, payload, timeout = self._request(prompt, system_prompt, schema, kwargs)
        async with aiohttp.ClientSession(timeout=aiohttp.ClientTimeout(total=timeout)) as session:
            async with session.post(url, headers=self._build_headers(), json=payload) as response:
                response.raise_for_status()
                data = await response.json(content_type=None)
        return self._content(data, schema)

    def generate_batch(
        self,
        prompts: List[str],
        system_prompt: Optional[str] = None,
        schema: Optional[Union[Type[BaseModel], dict]] = None,
        n: int = 1,
        *args,
        **kwargs,
    ) -> List[Union[str, dict]]:
        """Run batch chat completions by sequentially calling the proxy.

        Args:
            prompts: List of user prompts.
            system_prompt: Optional system prompt (applied to all prompts).
            schema: Either a Pydantic model or OpenAI-wrapped JSON schema dict.
            n: Number of completions to generate per prompt.

        Returns:
            List of str or dict responses, n results per prompt in order.
        """
        results: List[Union[str, dict]] = []
        for prompt in prompts:
            for _ in range(n):
                result = self.generate(
                    prompt,
                    system_prompt=system_prompt,
                    schema=schema,
                    **kwargs,
                )
                results.append(result)
        return results
