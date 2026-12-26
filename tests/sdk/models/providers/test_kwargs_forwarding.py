"""Providers that accept ``**kwargs`` must hand them to the LiteLLM constructor."""

import importlib
from unittest.mock import AsyncMock, patch

import pytest

from rhesis.sdk.models.factory import get_model
from rhesis.sdk.models.providers.litellm import LiteLLMEmbedder
from rhesis.sdk.models.request_timeout import scoped_request_timeout

PROVIDERS = [
    ("anthropic", "anthropic", "AnthropicLLM"),
    ("azure_ai", "azure_ai", "AzureAILLM"),
    ("azure", "azure_openai", "AzureOpenAILLM"),
    ("bedrock", "bedrock", "BedrockLLM"),
    ("cohere", "cohere", "CohereLLM"),
    ("gemini", "gemini", "GeminiLLM"),
    ("groq", "groq", "GroqLLM"),
    ("meta_llama", "meta_llama", "MetaLlamaLLM"),
    ("mistral", "mistral", "MistralLLM"),
    ("openai", "openai", "OpenAILLM"),
    ("openrouter", "openrouter", "OpenRouterLLM"),
    ("perplexity", "perplexity", "PerplexityLLM"),
    ("replicate", "replicate", "ReplicateLLM"),
    ("together_ai", "together_ai", "TogetherAILLM"),
]


@pytest.fixture(autouse=True)
def azure_env(monkeypatch):
    monkeypatch.setenv("AZURE_API_BASE", "https://example.invalid")
    monkeypatch.setenv("AZURE_API_VERSION", "2024-02-01")
    monkeypatch.setenv("AZURE_AI_API_BASE", "https://example.invalid")


@pytest.mark.parametrize("provider,module,class_name", PROVIDERS)
def test_constructor_forwards_kwargs(provider, module, class_name):
    cls = getattr(importlib.import_module(f"rhesis.sdk.models.providers.{module}"), class_name)

    def on_usage(usage):
        pass

    llm = cls(model_name="some-model", api_key="test-key", timeout=7.0, on_usage=on_usage)

    assert llm.timeout == 7.0
    assert llm.on_usage is on_usage


@pytest.mark.parametrize("provider,module,class_name", PROVIDERS)
def test_get_model_forwards_timeout(provider, module, class_name):
    llm = get_model(provider, "some-model", api_key="test-key", timeout=7.0)

    assert type(llm).__name__ == class_name
    assert llm.timeout == 7.0


EMBEDDERS = [
    ("bedrock", "bedrock", "BedrockEmbedder"),
    ("gemini", "gemini", "GeminiEmbedder"),
    ("openai", "openai", "OpenAIEmbedder"),
]


@pytest.mark.parametrize("provider,module,class_name", EMBEDDERS)
def test_embedder_constructor_forwards_api_base_and_timeout(provider, module, class_name):
    cls = getattr(importlib.import_module(f"rhesis.sdk.models.providers.{module}"), class_name)

    embedder = cls(
        model_name="some-model",
        api_key="test-key",
        api_base="https://example.invalid",
        timeout=7.0,
    )

    assert embedder.api_base == "https://example.invalid"
    assert embedder.timeout == 7.0


@pytest.mark.parametrize("provider,module,class_name", EMBEDDERS)
def test_get_model_forwards_embedder_api_base_and_timeout(provider, module, class_name):
    embedder = get_model(
        provider,
        "some-model",
        api_key="test-key",
        model_type="embedding",
        api_base="https://example.invalid",
        timeout=7.0,
    )

    assert type(embedder).__name__ == class_name
    assert embedder.api_base == "https://example.invalid"
    assert embedder.timeout == 7.0


@patch("rhesis.sdk.models.providers.litellm.embedding")
def test_litellm_embedder_passes_api_base_to_embedding(mock_embedding):
    mock_embedding.return_value = {"data": [{"embedding": [0.1, 0.2]}]}

    LiteLLMEmbedder("provider/embed", api_base="https://example.invalid", timeout=9).generate_batch(
        ["hi"]
    )

    assert mock_embedding.call_args.kwargs["api_base"] == "https://example.invalid"
    assert mock_embedding.call_args.kwargs["timeout"] == 9


@pytest.mark.asyncio
@patch("rhesis.sdk.models.providers.litellm.aembedding", new_callable=AsyncMock)
async def test_litellm_embedder_passes_api_base_to_aembedding(mock_aembedding):
    mock_aembedding.return_value = {"data": [{"embedding": [0.1, 0.2]}]}

    await LiteLLMEmbedder(
        "provider/embed", api_base="https://example.invalid", timeout=4
    ).a_generate("hi")

    assert mock_aembedding.call_args.kwargs["api_base"] == "https://example.invalid"
    assert mock_aembedding.call_args.kwargs["timeout"] == 4


@patch("rhesis.sdk.models.providers.litellm.embedding")
def test_litellm_embedder_batch_respects_scoped_timeout(mock_embedding):
    mock_embedding.return_value = {"data": [{"embedding": [0.1, 0.2]}]}

    with scoped_request_timeout(lambda: 45.0):
        LiteLLMEmbedder("provider/embed", timeout=9).generate_batch(["hi"])

    assert mock_embedding.call_args.kwargs["timeout"] == 45.0


@pytest.mark.asyncio
@patch("rhesis.sdk.models.providers.litellm.aembedding", new_callable=AsyncMock)
async def test_litellm_embedder_async_respects_scoped_timeout(mock_aembedding):
    mock_aembedding.return_value = {"data": [{"embedding": [0.1, 0.2]}]}

    with scoped_request_timeout(lambda: 60.0):
        await LiteLLMEmbedder("provider/embed", timeout=4).a_generate("hi")

    assert mock_aembedding.call_args.kwargs["timeout"] == 60.0


def test_litellm_embedder_keeps_positional_timeout():
    embedder = LiteLLMEmbedder("provider/embed", "test-key", None, 30.0)

    assert embedder.timeout == 30.0
