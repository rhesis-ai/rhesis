from rhesis.sdk.models.defaults import DEFAULT_LANGUAGE_MODELS, model_name_from_id
from rhesis.sdk.models.providers._api_key import resolve_api_key
from rhesis.sdk.models.providers.litellm import LiteLLM
from rhesis.sdk.models.providers.openai import ReasoningOffForTemperatureMixin

DEFAULT_MODEL = DEFAULT_LANGUAGE_MODELS["openrouter"]
DEFAULT_MODEL_NAME = model_name_from_id(DEFAULT_MODEL)


class OpenRouterLLM(ReasoningOffForTemperatureMixin, LiteLLM):
    PROVIDER = "openrouter"

    def __init__(self, model_name: str = DEFAULT_MODEL_NAME, api_key=None, **kwargs):
        """
        OpenRouterLLM: OpenRouter LLM Provider

        This class provides an interface to various language models via OpenRouter using LiteLLM.

        Args:
            model_name (str): The name of the model to use (default: "openai/gpt-6-luna").
            api_key (str, optional): API key for OpenRouter. If not provided, will use
             OPENROUTER_API_KEY from environment.

        Usage:
            >>> llm = OpenRouterLLM(model_name="anthropic/claude-3.5-sonnet")
            >>> result = llm.generate("Tell me a joke.")
            >>> print(result)

        If a Pydantic schema is provided to `generate`, the response will be validated and returned
        as a dict.

        Raises:
            ValueError: If the API key is not set.
        """
        api_key = resolve_api_key(api_key, "OPENROUTER_API_KEY")
        super().__init__(self.PROVIDER + "/" + model_name, api_key=api_key, **kwargs)

    def _reasoning_model_id(self) -> str:
        # litellm's map has no entries for OpenRouter routes, so look up the model behind the
        # route: openrouter/openai/gpt-6-luna is openai/gpt-6-luna.
        return self.model_name.removeprefix(self.PROVIDER + "/")
