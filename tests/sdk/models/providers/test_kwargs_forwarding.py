"""Providers that accept ``**kwargs`` must hand them to the LiteLLM constructor."""

import importlib

import pytest

from rhesis.sdk.models.factory import get_model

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
