from typing import Optional

from rhesis.sdk.models.defaults import (
    DEFAULT_EMBEDDING_MODELS,
    DEFAULT_LANGUAGE_MODELS,
    model_name_from_id,
)
from rhesis.sdk.models.providers._api_key import resolve_api_key
from rhesis.sdk.models.providers.litellm import LiteLLM, LiteLLMEmbedder

DEFAULT_MODEL = DEFAULT_LANGUAGE_MODELS["openai"]
DEFAULT_MODEL_NAME = model_name_from_id(DEFAULT_MODEL)
DEFAULT_EMBEDDING_MODEL = model_name_from_id(DEFAULT_EMBEDDING_MODELS["openai"])


def _supports_reasoning_effort_none(model_name: str) -> bool:
    """Whether litellm's model map lists reasoning_effort="none" for the model."""
    import litellm  # already loaded by the LiteLLM provider module

    try:
        return bool(litellm.get_model_info(model_name).get("supports_none_reasoning_effort"))
    except Exception:
        # get_model_info raises for a model that is not in the map
        return False


class ReasoningOffForTemperatureMixin:
    """Adds reasoning_effort="none" to a call that sets a temperature other than 1.

    GPT-5.x and GPT-6 models take a temperature other than 1 only with reasoning_effort "none";
    litellm refuses the call otherwise. The metric judges send temperature=0.0.
    """

    model_name: str

    def _reasoning_model_id(self) -> str:
        """The id litellm's model map knows the model by."""
        return self.model_name

    async def a_generate(self, *args, **kwargs):
        return await super().a_generate(*args, **self._reasoning_off_for_temperature(kwargs))

    def generate_batch(self, *args, **kwargs):
        return super().generate_batch(*args, **self._reasoning_off_for_temperature(kwargs))

    def _reasoning_off_for_temperature(self, kwargs: dict) -> dict:
        temperature = kwargs.get("temperature")
        if (
            temperature is not None
            and temperature != 1
            and kwargs.get("reasoning_effort") is None
            and _supports_reasoning_effort_none(self._reasoning_model_id())
        ):
            return {**kwargs, "reasoning_effort": "none"}
        return kwargs


class OpenAILLM(ReasoningOffForTemperatureMixin, LiteLLM):
    PROVIDER = "openai"

    def __init__(self, model_name=DEFAULT_MODEL_NAME, api_key=None, **kwargs):
        api_key = resolve_api_key(api_key, "OPENAI_API_KEY")
        super().__init__(self.PROVIDER + "/" + model_name, api_key=api_key, **kwargs)


class OpenAIEmbedder(LiteLLMEmbedder):
    """OpenAI embedder using text-embedding models.

    Args:
        model_name: The embedding model name (default: "text-embedding-3-small").
        api_key: OpenAI API key. If not provided, uses OPENAI_API_KEY env variable.
        dimensions: Optional embedding dimensions (supported by text-embedding-3-*).
        api_base: Optional base URL for the API endpoint.
        timeout: Optional per-request timeout in seconds.

    Usage:
        >>> embedder = OpenAIEmbedder()
        >>> embedding = embedder.generate("Hello, world!")
        >>> embeddings = embedder.generate_batch(["Hello", "World"], dimensions=256)
    """

    PROVIDER = "openai"

    def __init__(
        self,
        model_name: str = DEFAULT_EMBEDDING_MODEL,
        api_key: Optional[str] = None,
        dimensions: Optional[int] = None,
        **kwargs,
    ):
        api_key = resolve_api_key(api_key, "OPENAI_API_KEY")
        super().__init__(
            model_name=self.PROVIDER + "/" + model_name,
            api_key=api_key,
            dimensions=dimensions,
            **kwargs,
        )
