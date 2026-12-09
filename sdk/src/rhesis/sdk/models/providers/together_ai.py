import os

from rhesis.sdk.models.defaults import DEFAULT_LANGUAGE_MODELS, model_name_from_id
from rhesis.sdk.models.providers.litellm import LiteLLM

DEFAULT_MODEL = DEFAULT_LANGUAGE_MODELS["together_ai"]
DEFAULT_MODEL_NAME = model_name_from_id(DEFAULT_MODEL)


class TogetherAILLM(LiteLLM):
    PROVIDER = "together_ai"

    def __init__(self, model_name: str = DEFAULT_MODEL_NAME, api_key=None, **kwargs):
        """
        TogetherAILLM: Together AI LLM Provider

        This class provides an interface to the Together AI family of large language models via
        LiteLLM.

        Args:
            model_name (str): The name of the Together AI model to use
            (default: "togethercomputer/llama-2-70b-chat").  api_key (str, optional): API key for
            Together AI. If not provided, will use TOGETHERAI_API_KEY
            from environment.
            **kwargs: Additional LiteLLM constructor arguments (e.g., `timeout`, `on_usage`).

        Usage:
            >>> llm = TogetherAILLM(model_name="togethercomputer/llama-2-70b-chat")
            >>> result = llm.generate("Tell me a joke.")
            >>> print(result)

        If a Pydantic schema is provided to `generate`, the response will be validated and returned
        as a dict.

        Raises:
            ValueError: If the API key is not set.
        """
        api_key = api_key or os.getenv("TOGETHERAI_API_KEY")
        if api_key is None:
            raise ValueError("TOGETHERAI_API_KEY is not set")
        super().__init__(self.PROVIDER + "/" + model_name, api_key=api_key, **kwargs)
