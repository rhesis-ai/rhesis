from rhesis.sdk.models.defaults import DEFAULT_LANGUAGE_MODELS, model_name_from_id
from rhesis.sdk.models.providers._api_key import resolve_api_key
from rhesis.sdk.models.providers.litellm import LiteLLM

DEFAULT_MODEL = DEFAULT_LANGUAGE_MODELS["anthropic"]
DEFAULT_MODEL_NAME = model_name_from_id(DEFAULT_MODEL)


class AnthropicLLM(LiteLLM):
    PROVIDER = "anthropic"

    def __init__(self, model_name: str = DEFAULT_MODEL_NAME, api_key=None, **kwargs):
        """
        AnthropicLLM: Anthropic LLM Provider

        This class provides an interface to the Anthropic family of large language models via
        LiteLLM.

        Args:
            model_name (str): The name of the Anthropic model to use
                (default: "claude-haiku-5-5").
            api_key (str, optional): API key for Anthropic. If not provided,
            will use ANTHROPIC_API_KEY from environment.
            **kwargs: Additional LiteLLM constructor arguments (e.g., `timeout`, `on_usage`).

        Usage:
            >>> llm = AnthropicLLM(model_name="claude-haiku-5-5")
            >>> result = llm.generate("Tell me a joke.")
            >>> print(result)

        If a Pydantic schema is provided to `generate`, the response will be validated and returned
        as a dict.

        Raises:
            ValueError: If the API key is not set.
        """
        api_key = resolve_api_key(api_key, "ANTHROPIC_API_KEY")
        super().__init__(self.PROVIDER + "/" + model_name, api_key=api_key, **kwargs)
