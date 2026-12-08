from unittest.mock import Mock

from rhesis.sdk.models.factory import get_model
from rhesis.sdk.models.providers.ollama import OllamaLLM


class TestOllamaLLM:
    def test_init_forwards_timeout_and_on_usage(self):
        callback = Mock()
        llm = OllamaLLM(model_name="llama3.1", timeout=900, on_usage=callback)
        assert llm.model_name == "ollama_chat/llama3.1"
        assert llm.timeout == 900
        assert llm.on_usage is callback

    def test_get_model_ollama_forwards_timeout(self):
        llm = get_model("ollama", "llama3.1", timeout=900)
        assert isinstance(llm, OllamaLLM)
        assert llm.timeout == 900
