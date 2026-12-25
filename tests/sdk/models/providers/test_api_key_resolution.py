import os
from unittest.mock import patch

import pytest

from rhesis.sdk.models.providers.anthropic import AnthropicLLM
from rhesis.sdk.models.providers.azure_ai import AzureAILLM
from rhesis.sdk.models.providers.azure_openai import AzureOpenAILLM
from rhesis.sdk.models.providers.bedrock import BedrockEmbedder, BedrockLLM
from rhesis.sdk.models.providers.cohere import CohereLLM
from rhesis.sdk.models.providers.gemini import GeminiEmbedder, GeminiLLM
from rhesis.sdk.models.providers.groq import GroqLLM
from rhesis.sdk.models.providers.jev import JevDecisionModel
from rhesis.sdk.models.providers.meta_llama import MetaLlamaLLM
from rhesis.sdk.models.providers.mistral import MistralLLM
from rhesis.sdk.models.providers.native import RhesisEmbedder, RhesisLLM
from rhesis.sdk.models.providers.openai import OpenAIEmbedder, OpenAILLM
from rhesis.sdk.models.providers.openrouter import OpenRouterLLM
from rhesis.sdk.models.providers.perplexity import PerplexityLLM
from rhesis.sdk.models.providers.polyphemus import PolyphemusLLM
from rhesis.sdk.models.providers.replicate import ReplicateLLM
from rhesis.sdk.models.providers.together_ai import TogetherAILLM

PROVIDERS = [
    pytest.param(
        AnthropicLLM, "ANTHROPIC_API_KEY", "ANTHROPIC_API_KEY is not set", {}, id="anthropic"
    ),
    pytest.param(
        AzureAILLM,
        "AZURE_AI_API_KEY",
        "AZURE_AI_API_KEY is not set",
        {"api_base": "https://example.services.ai.azure.com"},
        id="azure_ai",
    ),
    pytest.param(
        AzureOpenAILLM,
        "AZURE_API_KEY",
        "AZURE_API_KEY is not set",
        {"api_base": "https://example.openai.azure.com"},
        id="azure_openai",
    ),
    pytest.param(
        BedrockLLM,
        "AWS_BEARER_TOKEN_BEDROCK",
        "AWS_BEARER_TOKEN_BEDROCK is not set",
        {},
        id="bedrock_llm",
    ),
    pytest.param(
        BedrockEmbedder,
        "AWS_BEARER_TOKEN_BEDROCK",
        "AWS_BEARER_TOKEN_BEDROCK is not set",
        {},
        id="bedrock_embedder",
    ),
    pytest.param(CohereLLM, "COHERE_API_KEY", "COHERE_API_KEY is not set", {}, id="cohere"),
    pytest.param(
        GeminiLLM,
        "GEMINI_API_KEY",
        "GEMINI_API_KEY or GOOGLE_API_KEY is not set",
        {},
        id="gemini_llm",
    ),
    pytest.param(
        GeminiEmbedder,
        "GEMINI_API_KEY",
        "GEMINI_API_KEY or GOOGLE_API_KEY is not set",
        {},
        id="gemini_embedder",
    ),
    pytest.param(GroqLLM, "GROQ_API_KEY", "GROQ_API_KEY is not set", {}, id="groq"),
    pytest.param(JevDecisionModel, "TYPESAFE_API_KEY", "TYPESAFE_API_KEY is not set", {}, id="jev"),
    pytest.param(MetaLlamaLLM, "LLAMA_API_KEY", "LLAMA_API_KEY is not set", {}, id="meta_llama"),
    pytest.param(MistralLLM, "MISTRAL_API_KEY", "MISTRAL_API_KEY is not set", {}, id="mistral"),
    pytest.param(RhesisLLM, "RHESIS_API_KEY", "RHESIS_API_KEY is not set", {}, id="rhesis_llm"),
    pytest.param(
        RhesisEmbedder, "RHESIS_API_KEY", "RHESIS_API_KEY is not set", {}, id="rhesis_embedder"
    ),
    pytest.param(OpenAILLM, "OPENAI_API_KEY", "OPENAI_API_KEY is not set", {}, id="openai_llm"),
    pytest.param(
        OpenAIEmbedder, "OPENAI_API_KEY", "OPENAI_API_KEY is not set", {}, id="openai_embedder"
    ),
    pytest.param(
        OpenRouterLLM, "OPENROUTER_API_KEY", "OPENROUTER_API_KEY is not set", {}, id="openrouter"
    ),
    pytest.param(
        PerplexityLLM,
        "PERPLEXITYAI_API_KEY",
        "PERPLEXITYAI_API_KEY is not set",
        {},
        id="perplexity",
    ),
    pytest.param(PolyphemusLLM, "RHESIS_API_KEY", "RHESIS_API_KEY is not set", {}, id="polyphemus"),
    pytest.param(
        ReplicateLLM, "REPLICATE_API_KEY", "REPLICATE_API_KEY is not set", {}, id="replicate"
    ),
    pytest.param(
        TogetherAILLM, "TOGETHERAI_API_KEY", "TOGETHERAI_API_KEY is not set", {}, id="together_ai"
    ),
]


@pytest.mark.parametrize("provider_cls,env_var,expected_error,extra_kwargs", PROVIDERS)
@pytest.mark.parametrize("blank_key", ["", "   ", "\t\n"])
def test_blank_env_api_key_raises(provider_cls, env_var, expected_error, extra_kwargs, blank_key):
    with patch.dict(os.environ, {env_var: blank_key}, clear=True):
        with pytest.raises(ValueError, match=expected_error):
            provider_cls(**extra_kwargs)


@pytest.mark.parametrize("provider_cls,env_var,expected_error,extra_kwargs", PROVIDERS)
@pytest.mark.parametrize("blank_key", ["", "   ", "\t\n"])
def test_blank_explicit_api_key_raises_when_env_unset(
    provider_cls, env_var, expected_error, extra_kwargs, blank_key
):
    with patch.dict(os.environ, {}, clear=True):
        with pytest.raises(ValueError, match=expected_error):
            provider_cls(api_key=blank_key, **extra_kwargs)


@pytest.mark.parametrize("provider_cls,env_var,expected_error,extra_kwargs", PROVIDERS)
def test_blank_explicit_api_key_falls_back_to_env(
    provider_cls, env_var, expected_error, extra_kwargs
):
    with patch.dict(os.environ, {env_var: "  env-secret-key  "}, clear=True):
        instance = provider_cls(api_key="   ", **extra_kwargs)
        assert instance.api_key == "env-secret-key"


@pytest.mark.parametrize("provider_cls,env_var,expected_error,extra_kwargs", PROVIDERS)
def test_explicit_api_key_is_stripped(provider_cls, env_var, expected_error, extra_kwargs):
    with patch.dict(os.environ, {}, clear=True):
        instance = provider_cls(api_key="  explicit-secret-key  ", **extra_kwargs)
        assert instance.api_key == "explicit-secret-key"
