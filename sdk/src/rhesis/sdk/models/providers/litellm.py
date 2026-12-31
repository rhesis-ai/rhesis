import json
import logging
from typing import AsyncGenerator, List, Optional, Type, Union

import jsonfinder
from pydantic import BaseModel

from rhesis.sdk._extras import requires_full_sdk

with requires_full_sdk("The LiteLLM model provider"):
    import litellm
    from litellm import acompletion, aembedding, batch_completion, embedding
    from litellm.utils import get_optional_params

from rhesis.sdk.async_utils import use_per_loop_litellm_logging_worker
from rhesis.sdk.config import DEFAULT_LLM_TIMEOUT
from rhesis.sdk.errors import NO_MODEL_NAME_PROVIDED
from rhesis.sdk.models.base import BaseEmbedder, BaseLLM, Embedding, ModelCall, UsageCallback
from rhesis.sdk.models.request_timeout import resolve_request_timeout
from rhesis.sdk.models.utils import validate_llm_response

logger = logging.getLogger(__name__)

litellm.suppress_debug_info = True
# Prevents "attached to a different loop" errors in threaded/Celery contexts.
litellm.disable_aiohttp_transport = True
use_per_loop_litellm_logging_worker()
for _logger_name in ("LiteLLM", "LiteLLM Router", "LiteLLM Proxy"):
    logging.getLogger(_logger_name).setLevel(logging.WARNING)


#: LiteLLM routes that turn a ``cache_control`` mark into a prompt cache: Anthropic's
#: cache breakpoints, and Gemini's cached content (on AI Studio and Vertex).
_CACHE_MARK_ROUTES = ("anthropic/", "gemini/", "vertex_ai/gemini", "vertex_ai/claude")


#: The sampling parameters that current Claude models no longer take.
_CLAUDE_SAMPLING_PARAMETERS = ("temperature", "top_p")
#: The LiteLLM routes that serve Claude under its own name.
_CLAUDE_ROUTES = ("anthropic", "azure_ai", "bedrock", "vertex_ai")


def _refused_claude_sampling(model_id: str, kwargs: dict) -> List[str]:
    """Names of the sampling parameters in *kwargs* that litellm refuses for a Claude model.

    Claude Opus 4.7 and the Claude models released after it take no ``top_p`` and no
    ``temperature`` other than 1, on Anthropic's API and on Azure, Bedrock and Vertex AI
    alike, and litellm refuses a call that sets one without sending it. Asks litellm's own
    check, without making a call. Returns nothing for other models: an OpenAI model that
    refuses a temperature takes it with reasoning off (see ``ReasoningOffForTemperatureMixin``).
    """
    given = [name for name in _CLAUDE_SAMPLING_PARAMETERS if kwargs.get(name) is not None]
    provider, _, model = model_id.partition("/")
    if not given or provider not in _CLAUDE_ROUTES or "claude" not in model.lower():
        return []
    refused = []
    for name in given:
        try:
            get_optional_params(model=model, custom_llm_provider=provider, **{name: kwargs[name]})
        except litellm.UnsupportedParamsError:
            refused.append(name)
    return refused


#: The one line a route with no ``response_format`` gets in its system prompt.
_JSON_ONLY_INSTRUCTION = "Reply with only a JSON object matching this JSON schema: {schema}"


def _refuses_response_format(model_id: str) -> bool:
    """True when litellm's route for *model_id* takes no ``response_format``.

    litellm's Cohere route raises ``UnsupportedParamsError`` for ``response_format``, so a
    call with a schema dies before it reaches the network. Asks litellm's own
    supported-parameter list, the same one the call checks, and leaves a route litellm does
    not know about unchanged.
    """
    provider, _, model = model_id.partition("/")
    try:
        supported = litellm.get_supported_openai_params(model=model, custom_llm_provider=provider)
    except Exception:
        return False
    return supported is not None and "response_format" not in supported


def _json_schema(schema: Union[Type[BaseModel], dict]) -> dict:
    """The bare JSON schema, whether *schema* is a Pydantic model or OpenAI-wrapped."""
    if isinstance(schema, type) and issubclass(schema, BaseModel):
        return schema.model_json_schema()
    return schema["json_schema"]["schema"]


def _with_json_only_instruction(
    messages: List[dict], schema: Union[Type[BaseModel], dict]
) -> List[dict]:
    """Ask for the JSON in the prompt, for a route that cannot carry ``response_format``.

    Only the system message changes: the caller's own messages are kept as they are.
    """
    instruction = _JSON_ONLY_INSTRUCTION.format(schema=json.dumps(_json_schema(schema)))
    if messages and messages[0].get("role") == "system":
        content = f"{messages[0].get('content') or ''}\n\n{instruction}".strip()
        return [{**messages[0], "content": content}, *messages[1:]]
    return [{"role": "system", "content": instruction}, *messages]


def _parse_json_reply(text: Optional[str], model_name: str) -> dict:
    """The JSON object in *text*, tolerating the prose a model wraps around it."""
    try:
        parsed = json.loads(text or "")
    except json.JSONDecodeError:
        parsed = None
    if isinstance(parsed, dict):
        return parsed
    # The last object is the answer when a reply shows an example first.
    found = [obj for _, _, obj in jsonfinder.jsonfinder(text or "") if isinstance(obj, dict)]
    if found:
        return found[-1]
    raise ValueError(
        f"Model {model_name!r} takes no response_format and its reply held no JSON object "
        "to validate against the schema"
    )


def _unique_ordered_model_ids(models: List[str]) -> List[str]:
    """Remove repeated model ids while keeping first-seen order (LiteLLM can repeat ids)."""
    return list(dict.fromkeys(models))


def _extract_message_content(message: object, *, has_schema: bool = False) -> Optional[str]:
    """Return message text, falling back to ``refusal`` when content is empty.

    ``message`` is a LiteLLM message object, or the plain dict of a raw HTTP response.
    """
    fields = message if isinstance(message, dict) else None
    content = fields.get("content") if fields is not None else getattr(message, "content", None)
    if content:
        return content
    refusal = fields.get("refusal") if fields is not None else getattr(message, "refusal", None)
    if isinstance(refusal, str) and refusal:
        if has_schema:
            raise ValueError(f"Model refused structured output request: {refusal}")
        return refusal
    return content


class LiteLLM(BaseLLM):
    PROVIDER: str

    def __init__(
        self,
        model_name: str,
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        api_version: Optional[str] = None,
        timeout: Optional[float] = None,
        on_usage: Optional[UsageCallback] = None,
    ):
        """
        LiteLLM: LiteLLM Provider for Model inference

        This class provides an interface for interacting with all models accessible through LiteLLM.

        Args:
            model_name (str): The name of the model to use including the provider.
            api_key (Optional[str]): The API key for authentication.
             If not provided, LiteLLM will handle it internally.
            api_base (Optional[str]): The base URL for the API endpoint.
                If not provided, LiteLLM uses its default or env vars.
            api_version (Optional[str]): The API version string
                (e.g. for Azure). If not provided, LiteLLM uses its
                default or env vars.
            timeout (Optional[float]): Per-request timeout in seconds. Defaults to
                ``DEFAULT_LLM_TIMEOUT``. Prevents a hung upstream call from blocking the
                worker thread indefinitely. A ``timeout`` kwarg passed to a ``generate``
                call overrides this per request.
            on_usage (Optional[UsageCallback]): Called with normalized token counts
                after each call. Accepted here (rather than only settable as an
                attribute after construction) so that every subclass in this family
                takes it as a constructor argument like any other provider.

        Usage:
            >>> llm = LiteLLM(model_name="provider/model", api_key="your_api_key")
            >>> result = llm.generate(prompt="Tell me a joke.", system_prompt="You are funny")
            >>> print(result)

        If a Pydantic schema is provided to `generate`, the response will be validated and returned
        as a dict.
        """
        self.api_key = api_key
        self.api_base = api_base
        self.api_version = api_version
        self.timeout = timeout if timeout is not None else DEFAULT_LLM_TIMEOUT
        if not model_name or not isinstance(model_name, str) or model_name.strip() == "":
            raise ValueError(NO_MODEL_NAME_PROVIDED)
        super().__init__(model_name, on_usage=on_usage)

    def load_model(self):
        """
        LiteLLM handles model loading internally, so no loading is needed
        """
        pass

    @property
    def caches_marked_prompts(self) -> bool:
        # Other routes either cache on their own (OpenAI) or may reject the mark.
        return self.model_name.startswith(_CACHE_MARK_ROUTES)

    async def a_generate(
        self,
        prompt: str = "",
        system_prompt: Optional[str] = None,
        schema: Optional[Union[Type[BaseModel], dict]] = None,
        stream: bool = False,
        messages: Optional[List[dict]] = None,
        *args,
        **kwargs,
    ) -> Union[str, dict, AsyncGenerator[str, None]]:
        """
        Run an async chat completion using LiteLLM, returning the response.
        The schema will be used to validate the response if provided.

        Called directly via ``await model.a_generate(...)`` or indirectly
        through ``model.generate(...)`` which bridges via ``run_sync()``.

        Args:
            prompt: The user prompt (ignored when ``messages`` is provided)
            system_prompt: Optional system prompt (ignored when ``messages``
                is provided)
            schema: Either a Pydantic model or OpenAI-wrapped JSON schema dict
            stream: When True, return an async generator of token chunks.
                Schema validation is skipped; the caller is responsible
                for parsing and validating the accumulated output.
            messages: Pre-built messages list for multi-turn conversations.
                When provided, ``prompt`` and ``system_prompt`` are ignored.

        Returns:
            str or dict when stream=False; AsyncGenerator[str, None] when
            stream=True.
        """
        if messages is None:
            messages = (
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ]
                if system_prompt
                else [{"role": "user", "content": prompt}]
            )
        kwargs = self._without_refused_sampling(kwargs)
        # A route with no response_format (Cohere) refuses the call, so ask for the JSON in
        # the prompt instead and leave the parameter out.
        json_only = bool(schema) and _refuses_response_format(self.model_name)
        if json_only:
            messages = _with_json_only_instruction(messages, schema)
        response_format = None if json_only else schema
        call = self._start_call([messages], kwargs, response_format=response_format)

        if stream:
            return self._a_generate_stream(
                messages, *args, call=call, response_format=response_format, **kwargs
            )

        # Connection: close prevents httpx from pooling the socket across
        # asyncio.run() calls (e.g. Celery tasks), which would cause
        # RuntimeError: Event loop is closed on teardown.
        extra_headers = {"Connection": "close", **(kwargs.pop("extra_headers", None) or {})}
        timeout = resolve_request_timeout(kwargs.pop("timeout", self.timeout))
        try:
            response = await acompletion(
                *args,
                model=self.model_name,
                messages=messages,
                response_format=response_format,
                api_key=self.api_key,
                api_base=self.api_base,
                api_version=self.api_version,
                extra_headers=extra_headers,
                timeout=timeout,
                **kwargs,
            )
            call.add_usage(getattr(response, "usage", None))
        except Exception:
            call.failed = True
            raise
        finally:
            call.finish()

        # Emitted for every LiteLLM-backed provider (vertex_ai, gemini,
        # openai, anthropic, ...), not just the Rhesis-native ones: whether
        # those tokens are billable is the caller's decision, expressed by
        # whether it passed an ``on_usage`` callback at all. A deployment
        # whose default model is, say, ``vertex_ai/gemini-2.5-flash`` runs on
        # the server's own credentials, so its tokens do need reporting.
        # ``_emit_usage`` no-ops when no callback is wired.
        self._emit_usage(getattr(response, "usage", None))

        choices = getattr(response, "choices", None)
        if not choices:
            raise ValueError(f"Model {self.model_name!r} returned no choices in response")

        response_content = _extract_message_content(choices[0].message, has_schema=bool(schema))  # type: ignore
        if schema:
            response_content = (
                _parse_json_reply(response_content, self.model_name)
                if json_only
                else json.loads(response_content)
            )
            validate_llm_response(response_content, schema)
            return response_content
        return response_content

    def _without_refused_sampling(self, kwargs: dict) -> dict:
        """Leave out a ``temperature`` or ``top_p`` that a Claude model does not take.

        The metric judges send temperature=0.0 to every model, and litellm would refuse
        the call. A value the caller set is left out in the same way, with a debug log.
        """
        refused = _refused_claude_sampling(self.model_name, kwargs)
        if not refused:
            return kwargs
        logger.debug("%s takes no %s, left out of the call", self.model_name, ", ".join(refused))
        return {k: v for k, v in kwargs.items() if k not in refused}

    async def generate_stream(
        self,
        prompt: str,
        system_prompt: Optional[str] = None,
        **kwargs,
    ) -> AsyncGenerator[str, None]:
        """Stream LLM response token-by-token via LiteLLM.

        Delegates to ``a_generate(stream=True)`` so that Vertex AI and other
        subclasses can inject provider-specific parameters before the streaming
        call reaches ``_a_generate_stream``.
        """
        result = await self.a_generate(
            prompt=prompt,
            system_prompt=system_prompt,
            stream=True,
            **kwargs,
        )
        async for chunk in result:
            yield chunk

    async def _a_generate_stream(
        self,
        messages: list,
        *args,
        call: Optional[ModelCall] = None,
        response_format: Optional[Union[Type[BaseModel], dict]] = None,
        **kwargs,
    ) -> AsyncGenerator[str, None]:
        """Yield token chunks from a streaming LiteLLM completion."""
        call = call or ModelCall()
        # Connection: close prevents httpx from pooling the socket across
        # asyncio.run() calls (e.g. Celery tasks), which would cause
        # RuntimeError: Event loop is closed on teardown.
        extra_headers = {"Connection": "close", **(kwargs.pop("extra_headers", None) or {})}
        timeout = resolve_request_timeout(kwargs.pop("timeout", self.timeout))
        # Without this, a streamed response never carries usage at all --
        # OpenAI-compatible streaming only includes it when explicitly
        # requested. A caller-supplied stream_options still wins.
        stream_options = kwargs.pop("stream_options", None) or {"include_usage": True}
        try:
            try:
                response = await acompletion(
                    *args,
                    model=self.model_name,
                    messages=messages,
                    response_format=response_format,
                    stream=True,
                    stream_options=stream_options,
                    api_key=self.api_key,
                    api_base=self.api_base,
                    api_version=self.api_version,
                    extra_headers=extra_headers,
                    timeout=timeout,
                    **kwargs,
                )
            except Exception:
                call.failed = True
                raise
            async for chunk in response:  # type: ignore[union-attr]
                # The chunk carrying usage (when stream_options requested it) is
                # a final, content-free one -- choices is empty on it, per
                # OpenAI streaming semantics. Emitted before the choices check
                # below so it isn't skipped along with "nothing to yield".
                call.add_usage(getattr(chunk, "usage", None))
                self._emit_usage(getattr(chunk, "usage", None))
                if not chunk.choices:
                    continue
                content = chunk.choices[0].delta.content
                if content:
                    yield content
        finally:
            # Also when the consumer stops early: the stream was opened, so no usage
            # means unreported output, not none.
            call.finish()

    def generate_batch(
        self,
        prompts: List[str],
        system_prompt: Optional[str] = None,
        schema: Optional[Union[Type[BaseModel], dict]] = None,
        n: int = 1,
        *args,
        **kwargs,
    ) -> List[Union[str, dict]]:
        """
        Run batch chat completions using LiteLLM, returning a list of responses.
        Each prompt generates n responses.

        Args:
            prompts: List of user prompts
            system_prompt: Optional system prompt (applied to all prompts)
            schema: Either a Pydantic model or OpenAI-wrapped JSON schema dict
            n: Number of completions to generate per prompt

        Returns:
            List of str or dict: Raw text if no schema, validated dicts if schema provided.
            The list contains n responses for each prompt, in order.
        """
        # Convert prompts to message format for litellm batch_completion
        if system_prompt:
            messages = [
                [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": prompt},
                ]
                for prompt in prompts
            ]
        else:
            messages = [[{"role": "user", "content": prompt}] for prompt in prompts]

        kwargs = self._without_refused_sampling(kwargs)
        # Same handling as a_generate: a route with no response_format (Cohere) refuses the
        # call, so the JSON is asked for in each prompt instead.
        json_only = bool(schema) and _refuses_response_format(self.model_name)
        if json_only:
            messages = [_with_json_only_instruction(one, schema) for one in messages]
        response_format = None if json_only else schema
        call = self._start_call(messages, kwargs, n, response_format=response_format)

        timeout = resolve_request_timeout(kwargs.pop("timeout", self.timeout))
        try:
            responses = batch_completion(
                *args,
                model=self.model_name,
                messages=messages,
                response_format=response_format,
                api_key=self.api_key,
                api_base=self.api_base,
                api_version=self.api_version,
                n=n,
                timeout=timeout,
                **kwargs,
            )
            for r in responses:
                call.add_usage(getattr(r, "usage", None))
        except Exception:
            call.failed = True
            raise
        finally:
            call.finish()

        # One aggregate emission for the whole batch rather than one per
        # prompt -- see ``BaseLLM._emit_usage_batch`` for why (the callback
        # queues a durable write). Bulk test generation runs through here,
        # so it is the single largest token consumer to account for.
        self._emit_usage_batch(getattr(r, "usage", None) for r in responses)

        # Extract content from responses (each response has n choices)
        results: List[Union[str, dict]] = []
        for response in responses:
            # batch_completion returns a failed request's exception in its place in the list.
            if isinstance(response, Exception):
                raise response
            choices = getattr(response, "choices", None)
            if not choices:
                raise ValueError(f"Model {self.model_name!r} returned no choices in response")
            for choice in choices:
                content = _extract_message_content(choice.message, has_schema=bool(schema))
                if schema:
                    content = (
                        _parse_json_reply(content, self.model_name)
                        if json_only
                        else json.loads(content)
                    )
                    validate_llm_response(content, schema)
                results.append(content)

        return results

    @classmethod
    def get_available_models(cls) -> List[str]:
        models_list = litellm.get_valid_models(
            custom_llm_provider=cls.PROVIDER,
            check_provider_endpoint=False,
        )
        # Remove provider prefix from model names
        models_list = [model.replace(cls.PROVIDER + "/", "") for model in models_list]
        # Remove vision models from the list
        models_list = [model for model in models_list if "vision" not in model]
        # Remove embedding models from the list
        models_list = [model for model in models_list if "embedding" not in model]
        # Remove audio models from the list
        models_list = [model for model in models_list if "audio" not in model]
        # Remove image models from the list
        models_list = [model for model in models_list if "image" not in model]
        # Remove video models from the list
        models_list = [model for model in models_list if "video" not in model]

        models_list = _unique_ordered_model_ids(models_list)
        return models_list


class LiteLLMEmbedder(BaseEmbedder):
    """LiteLLM-based embedder supporting multiple providers.

    This class provides an interface for generating embeddings using any model
    accessible through LiteLLM.

    Args:
        model_name: The name of the embedding model (e.g., "text-embedding-3-small").
        api_key: Optional API key. If not provided, LiteLLM uses environment variables.
        dimensions: Optional embedding dimensions (only supported by some models).
        api_base: Optional base URL for the API endpoint.
        timeout: Optional per-request timeout in seconds. Defaults to ``DEFAULT_LLM_TIMEOUT``.

    Usage:
        >>> embedder = LiteLLMEmbedder(model_name="text-embedding-3-small")
        >>> embedding = embedder.generate("Hello, world!")
        >>> embeddings = embedder.generate_batch(["Hello", "World"])
    """

    PROVIDER: str

    def __init__(
        self,
        model_name: str,
        api_key: Optional[str] = None,
        dimensions: Optional[int] = None,
        timeout: Optional[float] = None,
        api_base: Optional[str] = None,
    ):
        if not model_name or not isinstance(model_name, str) or model_name.strip() == "":
            raise ValueError(NO_MODEL_NAME_PROVIDED)
        super().__init__(model_name)
        self.api_key = api_key
        self.dimensions = dimensions
        self.api_base = api_base
        self.timeout = timeout if timeout is not None else DEFAULT_LLM_TIMEOUT

    async def a_generate(self, text: str, **kwargs) -> Embedding:
        """Generate embedding for a single text (async, via LiteLLM)."""
        if not isinstance(text, str):
            raise TypeError(f"text must be a string, got {type(text).__name__}")

        dimensions = kwargs.pop("dimensions", self.dimensions)
        api_base = kwargs.pop("api_base", self.api_base)
        timeout = resolve_request_timeout(kwargs.pop("timeout", self.timeout))

        response = await aembedding(
            model=self.model_name,
            input=[text],
            api_key=self.api_key,
            api_base=api_base,
            dimensions=dimensions,
            timeout=timeout,
            **kwargs,
        )
        return response["data"][0]["embedding"]

    def generate_batch(self, texts: List[str], **kwargs) -> List[Embedding]:
        """Generate embeddings for multiple texts.

        Args:
            texts: List of input texts to embed.
            **kwargs: Additional parameters passed to litellm.embedding().

        Returns:
            A list of embedding vectors, one for each input text.

        Raises:
            TypeError: If texts is not a list or contains non-string elements.
        """
        if not isinstance(texts, list):
            raise TypeError(f"texts must be a list, got {type(texts).__name__}")
        if not all(isinstance(t, str) for t in texts):
            raise TypeError("all elements in texts must be strings")

        # Allow overriding dimensions per call
        dimensions = kwargs.pop("dimensions", self.dimensions)
        api_base = kwargs.pop("api_base", self.api_base)
        timeout = resolve_request_timeout(kwargs.pop("timeout", self.timeout))

        response = embedding(
            model=self.model_name,
            input=texts,
            api_key=self.api_key,
            api_base=api_base,
            dimensions=dimensions,
            timeout=timeout,
            **kwargs,
        )
        return [item["embedding"] for item in response["data"]]

    @classmethod
    def get_available_models(cls) -> List[str]:
        models_list = litellm.get_valid_models(
            custom_llm_provider=cls.PROVIDER,
            check_provider_endpoint=False,
        )
        models_list = [model.replace(cls.PROVIDER + "/", "") for model in models_list]
        # Keep ONLY embedding models (opposite of LiteLLM filtering)
        models_list = [model for model in models_list if "embedding" in model.lower()]

        models_list = _unique_ordered_model_ids(models_list)
        return models_list
