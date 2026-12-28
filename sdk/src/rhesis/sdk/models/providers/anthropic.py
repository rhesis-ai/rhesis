import logging

from rhesis.sdk.models.defaults import DEFAULT_LANGUAGE_MODELS, model_name_from_id
from rhesis.sdk.models.providers._api_key import resolve_api_key
from rhesis.sdk.models.providers.litellm import LiteLLM

logger = logging.getLogger(__name__)

DEFAULT_MODEL = DEFAULT_LANGUAGE_MODELS["anthropic"]
DEFAULT_MODEL_NAME = model_name_from_id(DEFAULT_MODEL)


#: The sampling parameters that Claude Opus 4.7 and later models no longer take.
_SAMPLING_PARAMETERS = ("temperature", "top_p")


def _litellm_refuses(model_name: str, parameter: str, value) -> bool:
    """Whether litellm's own check refuses the parameter for the model, without a call."""
    import litellm  # already loaded by the LiteLLM provider module
    from litellm.utils import get_optional_params

    try:
        get_optional_params(model=model_name, custom_llm_provider="anthropic", **{parameter: value})
    except litellm.UnsupportedParamsError:
        return True
    return False


class AnthropicLLM(LiteLLM):
    PROVIDER = "anthropic"

    def __init__(self, model_name: str = DEFAULT_MODEL_NAME, api_key=None, **kwargs):
        """
        AnthropicLLM: Anthropic LLM Provider

        This class provides an interface to the Anthropic family of large language models via
        LiteLLM.

        Claude Opus 4.7 and later models take no `top_p` and no `temperature` other than 1, and
        litellm refuses a call that sets one. The metric judges send temperature=0.0, so for
        these models the two parameters are left out of the call.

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

    async def a_generate(self, *args, **kwargs):
        return await super().a_generate(*args, **self._without_refused_sampling(kwargs))

    def generate_batch(self, *args, **kwargs):
        return super().generate_batch(*args, **self._without_refused_sampling(kwargs))

    def _without_refused_sampling(self, kwargs: dict) -> dict:
        model_name = model_name_from_id(self.model_name)
        refused = [
            name
            for name in _SAMPLING_PARAMETERS
            if kwargs.get(name) is not None and _litellm_refuses(model_name, name, kwargs[name])
        ]
        if not refused:
            return kwargs
        logger.debug("%s takes no %s, left out of the call", self.model_name, ", ".join(refused))
        return {k: v for k, v in kwargs.items() if k not in refused}
