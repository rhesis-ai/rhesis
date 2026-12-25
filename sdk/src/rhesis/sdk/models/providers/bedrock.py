from typing import List, Optional

from rhesis.sdk.models.defaults import (
    DEFAULT_EMBEDDING_MODELS,
    DEFAULT_LANGUAGE_MODELS,
    model_name_from_id,
)
from rhesis.sdk.models.providers._api_key import resolve_api_key

# Imported through the provider module so a slim install gets its "install [all]" error.
from rhesis.sdk.models.providers.litellm import LiteLLM, LiteLLMEmbedder, litellm

DEFAULT_MODEL = DEFAULT_LANGUAGE_MODELS["bedrock"]
DEFAULT_MODEL_NAME = model_name_from_id(DEFAULT_MODEL)
DEFAULT_EMBEDDING_MODEL = DEFAULT_EMBEDDING_MODELS["bedrock"]
DEFAULT_EMBEDDING_MODEL_NAME = model_name_from_id(DEFAULT_EMBEDDING_MODEL)

# Modes LiteLLM records for Bedrock models that can answer a chat request.
_TEXT_MODES = frozenset({"chat", "completion"})


class BedrockLLM(LiteLLM):
    """Amazon Bedrock LLM provider via LiteLLM.

    Authenticates with a Bedrock API key, which LiteLLM sends as a bearer token.
    https://docs.aws.amazon.com/bedrock/latest/userguide/api-keys.html

    Args:
        model_name: Bedrock model or inference profile ID
            (e.g. ``"us.anthropic.claude-sonnet-4-5-20250929-v1:0"``).
        api_key: Bedrock API key. Falls back to ``AWS_BEARER_TOKEN_BEDROCK``.
        api_base: Regional Bedrock runtime URL
            (e.g. ``"https://bedrock-runtime.eu-central-1.amazonaws.com"``). Without it,
            LiteLLM picks the region from ``AWS_REGION_NAME``/``AWS_REGION``, else us-west-2.

    Raises:
        ValueError: If neither ``api_key`` nor ``AWS_BEARER_TOKEN_BEDROCK`` is set.

    Usage:
        >>> llm = BedrockLLM(
        ...     model_name="us.anthropic.claude-sonnet-4-5-20250929-v1:0",
        ...     api_key="your-bedrock-api-key",
        ... )
        >>> result = llm.generate("Hello!")
    """

    PROVIDER = "bedrock"

    def __init__(
        self,
        model_name: str = DEFAULT_MODEL_NAME,
        api_key: Optional[str] = None,
        api_base: Optional[str] = None,
        **kwargs,
    ):
        # Without a key LiteLLM would sign with whatever AWS credentials the process has.
        api_key = resolve_api_key(api_key, "AWS_BEARER_TOKEN_BEDROCK")

        super().__init__(
            self.PROVIDER + "/" + model_name,
            api_key=api_key,
            api_base=api_base,
            **kwargs,
        )

    @classmethod
    def get_available_models(cls) -> List[str]:
        """Bedrock IDs that can generate text.

        LiteLLM's Bedrock list also holds embedding, image, rerank and realtime models,
        and pricing variants such as ``512-x-512/50-steps/<id>``.
        """
        models = []
        for model in super().get_available_models():
            mode = litellm.model_cost.get(f"{cls.PROVIDER}/{model}", {}).get("mode")
            if mode is None:
                mode = litellm.model_cost.get(model, {}).get("mode")
            # Some current Claude entries carry no mode; only a known non-text mode excludes.
            if "/" not in model and (mode is None or mode in _TEXT_MODES):
                models.append(model)
        return models


class BedrockEmbedder(LiteLLMEmbedder):
    """Amazon Bedrock embedder via LiteLLM.

    Authenticates with a Bedrock API key, which LiteLLM sends as a bearer token.
    https://docs.aws.amazon.com/bedrock/latest/userguide/api-keys.html

    Titan Text Embeddings V2 supports dimensions 256, 512, or 1024; Rhesis stores
    vectors in fixed-size pgvector columns (384, 768, 1024, 1536), so the working
    overlap is 1024.

    Args:
        model_name: Bedrock embedding model ID
            (e.g. ``"amazon.titan-embed-text-v2:0"``).
        api_key: Bedrock API key. Falls back to ``AWS_BEARER_TOKEN_BEDROCK``.
        dimensions: Output vector size (Titan V2: 256, 512, or 1024).
        api_base: Optional base URL for the API endpoint.
        timeout: Optional per-request timeout in seconds.

    Raises:
        ValueError: If neither ``api_key`` nor ``AWS_BEARER_TOKEN_BEDROCK`` is set.

    Usage:
        >>> embedder = BedrockEmbedder(api_key="your-bedrock-api-key", dimensions=1024)
        >>> embedding = embedder.generate("Hello, world!")
    """

    PROVIDER = "bedrock"

    def __init__(
        self,
        model_name: str = DEFAULT_EMBEDDING_MODEL_NAME,
        api_key: Optional[str] = None,
        dimensions: Optional[int] = None,
        api_base: Optional[str] = None,
        **kwargs,
    ):
        api_key = resolve_api_key(api_key, "AWS_BEARER_TOKEN_BEDROCK")

        super().__init__(
            model_name=self.PROVIDER + "/" + model_name,
            api_key=api_key,
            dimensions=dimensions,
            api_base=api_base,
            **kwargs,
        )

    @classmethod
    def get_available_models(cls) -> List[str]:
        """Bedrock IDs that produce embeddings.

        Filters by LiteLLM's ``mode`` metadata instead of model name, because
        Titan's ID contains ``embed`` but not ``embedding``.
        """
        all_models = litellm.get_valid_models(
            custom_llm_provider=cls.PROVIDER,
            check_provider_endpoint=False,
        )
        models = []
        for raw in all_models:
            name = raw.replace(cls.PROVIDER + "/", "")
            mode = litellm.model_cost.get(f"{cls.PROVIDER}/{name}", {}).get("mode")
            if mode is None:
                mode = litellm.model_cost.get(name, {}).get("mode")
            if "/" not in name and mode == "embedding":
                models.append(name)
        return models
