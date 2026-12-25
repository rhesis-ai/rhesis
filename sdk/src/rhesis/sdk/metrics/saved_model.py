"""A metric judging with a model saved on the platform: ``model=Models.pull(name=...)``."""

from typing import Any, Dict, List, Optional

from rhesis.sdk.entities.model import Model
from rhesis.sdk.models.base import BaseLLM, ModelCallRefused

#: On the model a metric judges with here: the platform's ``Model`` it was built from.
_SAVED_AS = "_saved_as"


class _PlatformOnlyModel(BaseLLM):
    """A saved model this machine can't call, such as one whose key it doesn't have. The
    platform can, so the metric can still be saved and used in runs."""

    def __init__(self, saved: Model, reason: str):
        self._refusal = (
            f"its model {saved.name!r} can't be used on this machine: {reason}. "
            "Test runs on the platform can use it."
        )
        super().__init__(saved.model_name or "")

    def load_model(self, *args: Any, **kwargs: Any) -> None:
        return None

    def generate(self, *args: Any, **kwargs: Any) -> Any:
        raise ModelCallRefused(self._refusal)

    async def a_generate(self, *args: Any, **kwargs: Any) -> Any:
        raise ModelCallRefused(self._refusal)

    def generate_batch(self, *args: Any, **kwargs: Any) -> List[Any]:
        raise ModelCallRefused(self._refusal)


def model_to_judge_with(saved: Model) -> Any:
    try:
        model = saved.get_model_instance()
    except (ValueError, ImportError) as e:
        model = _PlatformOnlyModel(saved, str(e))
    setattr(model, _SAVED_AS, saved)
    return model


def saved_model_id(metric: Any) -> Optional[str]:
    """The id of the platform's model the metric judges with; None for the default one."""
    # Through __dict__: any attribute of a mock exists.
    saved = getattr(getattr(metric, "model", None), "__dict__", {}).get(_SAVED_AS)
    if saved is None:
        return metric.model_id
    if not saved.id:
        raise ValueError(
            f"Metric {metric.name!r} can't be saved: its model {saved.name!r} is not saved yet. "
            "Call push() on the model first."
        )
    return str(saved.id)


def note_saved(metric: Any, record: Dict[str, Any]) -> None:
    """Note the name and model the platform has for the metric, to tell when they change."""
    model_id = str(record["model_id"]) if record.get("model_id") else None
    vars(metric).update(model_id=model_id, _saved=(metric.name, model_id))
