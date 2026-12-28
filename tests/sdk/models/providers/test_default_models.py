"""Defaults that replaced models their providers no longer serve to new users."""

import pytest

from rhesis.sdk.models.providers.cohere import CohereLLM
from rhesis.sdk.models.providers.groq import GroqLLM
from rhesis.sdk.models.providers.together_ai import TogetherAILLM

DEFAULTS = [
    # llama3-8b-8192 was shut down on 2025-08-30
    pytest.param(GroqLLM, "groq/openai/gpt-oss-20b", id="groq"),
    # Llama 2 70B chat was removed on 2024-08-22
    pytest.param(TogetherAILLM, "together_ai/Qwen/Qwen3.5-9B", id="together_ai"),
    # command-r-plus has been closed to new customers since 2025-09-15
    pytest.param(CohereLLM, "cohere/command-a-03-2025", id="cohere"),
]


@pytest.mark.parametrize("llm_class, model_id", DEFAULTS)
def test_default_model(llm_class, model_id):
    assert llm_class(api_key="test_key").model_name == model_id


@pytest.mark.parametrize("llm_class, model_id", DEFAULTS)
def test_default_model_takes_temperature_zero(llm_class, model_id):
    from litellm.utils import get_optional_params

    provider, model = model_id.split("/", 1)
    # litellm's own check, without making a call: it raises for a parameter the model refuses.
    sent = get_optional_params(model=model, custom_llm_provider=provider, temperature=0.0)
    assert sent["temperature"] == 0.0
