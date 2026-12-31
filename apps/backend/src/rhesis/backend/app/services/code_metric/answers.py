"""A model's answer in a given shape, asked again once when it doesn't fit."""

from typing import Any, Callable, Optional, TypeVar

from pydantic import BaseModel, ValidationError

from rhesis.sdk.models.base import BaseLLM

Answer = TypeVar("Answer", bound=BaseModel)


def ask(
    model: BaseLLM,
    prompt: str,
    schema: type[Answer],
    check: Optional[Callable[[Answer], Any]] = None,
) -> Answer:
    """The model's answer as ``schema``, passing ``check``, which raises ValueError.

    Raises ValueError when the second answer doesn't fit either, and RuntimeError when the
    model answers with an error.
    """
    try:
        return _ask(model, prompt, schema, check)
    except ValueError as e:
        retry = f"{prompt}\n\nYour previous answer was rejected: {_problem(e)}\nAnswer again."
    return _ask(model, retry, schema, check)


def _ask(model, prompt, schema, check):
    response = model.generate(prompt, schema=schema)
    if isinstance(response, dict) and "error" in response:
        raise RuntimeError(str(response["error"]))
    answer = schema.model_validate(
        response if isinstance(response, dict) else response.model_dump()
    )
    if check is not None:
        check(answer)
    return answer


def _problem(error: ValueError) -> str:
    if isinstance(error, ValidationError):
        return "; ".join(
            f"{'.'.join(map(str, e['loc'])) or 'answer'}: {e['msg']}" for e in error.errors()
        )
    return str(error)
