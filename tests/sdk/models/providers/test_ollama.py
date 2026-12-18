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

    def test_api_base_defaults_to_localhost(self, monkeypatch):
        monkeypatch.delenv("OLLAMA_API_BASE", raising=False)
        assert OllamaLLM().api_base == "http://localhost:11434"

    def test_api_base_reads_env_var(self, monkeypatch):
        monkeypatch.setenv("OLLAMA_API_BASE", "http://ollama:11434")
        assert OllamaLLM().api_base == "http://ollama:11434"

    def test_explicit_api_base_wins_over_env_var(self, monkeypatch):
        monkeypatch.setenv("OLLAMA_API_BASE", "http://ollama:11434")
        llm = OllamaLLM(api_base="http://explicit:11434")
        assert llm.api_base == "http://explicit:11434"
