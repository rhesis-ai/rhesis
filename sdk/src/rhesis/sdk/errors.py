# Error messages used in the SDK. This file makes it easier to find and edit the used Error messages

# For this file too long lines are fine for better readability
# flake8: noqa: E501


class RebuiltFromInitArgs:
    """Mixin for exceptions whose ``__init__`` takes more than the message.

    An exception pickles as ``cls(*self.args)``, and ``args`` holds only what was passed
    on to ``Exception.__init__``, usually the message. Unpickling then calls ``__init__``
    with the wrong arguments, so Celery reports ``UnpickleableExceptionWrapper`` instead
    of the real error. This keeps the constructor arguments and rebuilds from those.
    """

    def __new__(cls, *args, **kwargs):
        self = super().__new__(cls, *args, **kwargs)
        self._init_args = (args, kwargs)
        return self

    def __reduce__(self):
        args, kwargs = self._init_args
        return _rebuild_exception, (type(self), args, kwargs), self.__dict__


def _rebuild_exception(cls, args, kwargs):
    return cls(*args, **kwargs)


class RhesisAPIError(Exception):
    """Raised when a Rhesis API request fails."""

    def __init__(self, message, status_code=None, response_content=None):
        self.status_code = status_code
        self.response_content = response_content
        super().__init__(message)


# LLM Errors
NO_MODEL_NAME_PROVIDED = "The model name is not valid. Please provide a non-empty string."
HUGGINGFACE_MODEL_NOT_LOADED = "Hugging Face model is not loaded. Set auto_loading=True to load it manually using `load_model()`."
MODEL_RELOAD_WARNING = "WARNING: The model {} is already loaded. It will be reloaded."
WARNING_TOKENIZER_ALREADY_LOADED_RELOAD = (
    "WARNING: The tokenizer for model {} is already loaded. It will be reloaded."
)
