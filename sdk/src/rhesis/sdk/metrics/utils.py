## TODO - move this file to the backend
import asyncio
import inspect
import logging
from copy import copy, deepcopy
from dataclasses import asdict, fields, replace
from enum import StrEnum
from functools import wraps
from typing import Any, Callable, Dict, Optional

import tenacity

from rhesis.sdk.metrics.base import MetricConfig, MetricResult
from rhesis.sdk.metrics.constants import ThresholdOperator
from rhesis.sdk.metrics.metric_input import OPTIONAL_TEXT

logger = logging.getLogger(__name__)

#: Sent as empty when they have no value.
_CLEARABLE_TEXT = ("evaluation_prompt", *OPTIONAL_TEXT)


#: The classes ``Metric(...)`` makes.
_OWN_JUDGES = ("CategoricalJudge", "NumericJudge")


class MetricConfigKey(StrEnum):
    """Keys of a metric's ``config`` on the platform besides its class's own settings."""

    TARGET = "target"
    TARGET_NOTE = "target_note"


class SavedTargetField(StrEnum):
    """How a metric names the saved target it follows, in the API."""

    REFERENCE = "saved_target"
    """On a metric read: ``{"id", "name"}``, or null."""
    ID = "saved_target_id"
    NAME = "saved_target_name"


def _judge_settings() -> tuple:
    """A judge's settings the backend keeps in the metric's ``config``, beside its target."""
    from rhesis.sdk.metrics.providers.native.configs import (
        JUDGE_INPUT_KEY,
        TRACE_TEXT_MAX_CHARS_KEY,
    )

    return (JUDGE_INPUT_KEY, TRACE_TEXT_MAX_CHARS_KEY)


def sdk_config_to_backend_config(config: Dict[str, Any]) -> Dict[str, Any]:
    # id/nano_id are server-owned. MetricConfig always carries id (it's a dataclass field, so
    # asdict emits it), but the backend assigns it; the update path addresses the metric by
    # id in the URL instead.
    config.pop("id", None)
    config.pop("nano_id", None)

    # Only from the judges that hold them: another class's False would replace a stored True.
    if config.get("class_name") in _OWN_JUDGES:
        config["ground_truth_required"] = config.pop("requires_ground_truth", None)
    if config.get("class_name") == "CategoricalJudge":
        config["context_required"] = config.pop("requires_context", None)

    if config.get("passing_categories"):
        config["reference_score"] = config.get("passing_categories")[0]
    else:
        config["reference_score"] = None

    # The backend keeps the target, and a judge's reading, in the metric's config. Without a
    # target it stores the metric's default on create and keeps the stored one on update. A
    # judge always sends its reading, so switching back to the input and output sticks.
    target = config.pop(MetricConfigKey.TARGET, None)
    settings = {key: config.pop(key) for key in _judge_settings() if key in config}
    settings = {
        key: getattr(value, "value", value) for key, value in settings.items() if value is not None
    }
    if target is not None:
        settings[MetricConfigKey.TARGET.value] = target
    if settings:
        config["config"] = settings

    # A followed saved target goes by id once known, else by name. The platform keeps the
    # pass rule of the target sent with it and takes the rest from the saved target.
    reference = config.pop(SavedTargetField.REFERENCE, None)
    if reference is not None:
        if isinstance(reference, dict):
            from rhesis.sdk.metrics.saved_targets import SavedTargetReference

            reference = SavedTargetReference.model_validate(reference)
        if reference.id:
            config[SavedTargetField.ID.value] = reference.id
        else:
            config[SavedTargetField.NAME.value] = reference.name

    # Convert backend enum to string for backend API
    if config.get("backend"):
        backend = config["backend"]
        config["backend_type"] = backend.value if hasattr(backend, "value") else str(backend)
        # Remove the old backend field as backend expects backend_type
        config.pop("backend", None)

    # Convert metric_type enum to string for backend API
    if config.get("metric_type"):
        metric_type = config["metric_type"]
        config["metric_type"] = (
            metric_type.value if hasattr(metric_type, "value") else str(metric_type)
        )

    return config


def backend_config_to_sdk_config(config: Dict[str, Any]) -> Dict[str, Any]:
    config["requires_ground_truth"] = config.pop("ground_truth_required", None)
    config["requires_context"] = config.pop("context_required", None)

    settings = config.pop("config", None)
    if isinstance(settings, dict):
        for key in (MetricConfigKey.TARGET.value, *_judge_settings()):
            if settings.get(key) is not None:
                config[key] = settings[key]

    # A metric following a saved target carries it as its target, split into the saved
    # definition and the metric's own pass rule.
    config.pop(SavedTargetField.ID, None)
    reference = config.pop(SavedTargetField.REFERENCE, None)
    if isinstance(reference, dict):
        from rhesis.sdk.metrics.saved_targets import SavedTargetReference

        config[MetricConfigKey.TARGET.value] = SavedTargetReference.from_metric(
            reference, config.get(MetricConfigKey.TARGET)
        )

    # Convert backend_type back to backend enum for SDK
    if config.get("backend_type"):
        from rhesis.sdk.metrics.base import Backend

        backend_type = config.pop("backend_type")
        if isinstance(backend_type, dict) and "type_value" in backend_type:
            # Handle nested backend_type structure from API
            config["backend"] = Backend(backend_type["type_value"])
        else:
            # Handle simple string backend_type
            config["backend"] = Backend(backend_type)

    # Convert metric_type strings back to enum values for SDK
    if config.get("metric_type"):
        from rhesis.sdk.metrics.base import MetricType

        metric_type = config["metric_type"]
        if isinstance(metric_type, dict) and "type_value" in metric_type:
            # Handle nested metric_type structure from API
            config["metric_type"] = MetricType(metric_type["type_value"])
        else:
            # Handle simple string metric_type
            config["metric_type"] = MetricType(metric_type)

    return config


def _by_value(value: Any) -> Any:
    """A copy that metric.categories.append(...) doesn't change."""
    try:
        return deepcopy(value)
    except Exception:  # a class of your own may keep a client or a lock in its config
        return copy(value)


def remember_settings(metric: Any) -> None:
    """Note the settings a metric has now, for ``take_edits`` to tell what changed since."""
    names = (field.name for field in fields(metric.config) if field.name != "id")
    held = {name: getattr(metric, name) for name in names if hasattr(metric, name)}
    metric._remembered = _by_value(held), _by_value(metric.config)


def set_explanation(metric: Any, explanation: Optional[str]) -> None:
    """The judges take no ``explanation`` when created, so it is set on them afterwards."""
    metric.explanation = metric.config.explanation = explanation
    remember_settings(metric)


def _cleared(metric: Any, name: str) -> Any:
    """What to send for a setting with no value: empty or its default, as the API reads a null
    in an update as "not sent"."""
    from rhesis.sdk.metrics.targets import default_target
    from rhesis.sdk.metrics.trace_text import TRACE_TEXT_MAX_CHARS

    if name in _CLEARABLE_TEXT:
        return ""
    if name == "trace_text_max_chars":
        return TRACE_TEXT_MAX_CHARS
    if name == "threshold_operator":
        return ThresholdOperator.GREATER_THAN_OR_EQUAL
    return default_target(metric) if name == "target" else None


def replacing(metric: Any, config: MetricConfig) -> MetricConfig:
    """``config`` to replace another metric's settings with, leaving none of the old ones."""
    names = [*_CLEARABLE_TEXT, "trace_text_max_chars"]
    if config.saved_target is None:
        names.append("target")
    unset = [name for name in names if getattr(config, name, "") is None]
    return replace(config, **{name: _cleared(metric, name) for name in unset})


def take_edits(metric: Any) -> None:
    """Bring together what changed since the metric was made, on the metric
    (``metric.threshold = 8``) or on its config. Both hold the result, checked as when
    creating a metric."""
    if not hasattr(metric, "_remembered"):
        return
    held, config = metric._remembered
    before = {f.name: getattr(config, f.name) for f in fields(config) if f.name != "id"}
    edits = {k: getattr(metric.config, k) for k, v in before.items()}
    edits = {k: v for k, v in edits.items() if v != before[k]}
    edits.update((k, getattr(metric, k)) for k, v in held.items() if getattr(metric, k) != v)
    if not edits:
        return
    _check_edits(metric, {**before, **held}, edits)
    edits = {k: _cleared(metric, k) if v is None else v for k, v in edits.items()}
    if "target" in edits:
        # A target of its own replaces the saved target the metric followed.
        edits.setdefault("saved_target", None)
    metric.config = replace(metric.config, **edits)
    for name in held:
        value = getattr(metric.config, name)
        if name in edits or value != getattr(config, name):
            setattr(metric, name, value)
    remember_settings(metric)


def _check_edits(metric: Any, held: Dict[str, Any], edits: Dict[str, Any]) -> None:
    """Refuse what ``Metric(...)`` would refuse, for the metrics it makes."""
    from rhesis.sdk.metrics.metric import METRIC_SETTINGS
    from rhesis.sdk.metrics.metric_input import check_changes

    if metric.class_name not in _OWN_JUDGES:
        return
    after = {**held, **edits}
    if "target" not in edits:  # A followed saved target is checked where it is defined.
        held, after = ({k: v for k, v in s.items() if k != "target"} for s in (held, after))
    before, after = (
        {k: v for k, v in s.items() if k in METRIC_SETTINGS and v is not None}
        for s in (held, after)
    )
    check_changes(held.get("name"), before, after)


def metric_push_body(config: MetricConfig, updating: bool) -> Dict[str, Any]:
    """The body that creates (or, ``updating``, updates) a metric from ``config``.

    The metric's pass rule goes with its saved target's definition, so for one given by name it
    is read from the platform first: an update sent without it would keep the old pass rule.
    On an update, a target of the metric's own detaches it from a saved target it followed.
    """
    reference = config.saved_target
    unknown = reference is not None and reference.definition is None
    if unknown and (reference.pass_rule or updating):
        from rhesis.sdk.entities.saved_target import SavedTargets

        saved = SavedTargets.pull(id=reference.id, name=None if reference.id else reference.name)
        reference = saved.reference(aggregate=reference.aggregate, min_share=reference.min_share)
        config.saved_target = reference
        config.target = reference.target().to_config()
    body = sdk_config_to_backend_config(asdict(config))
    if not updating and body.get("evaluation_prompt") is None:
        body["evaluation_prompt"] = ""  # The API needs one; the judge then uses its own.
    if updating and reference is None and config.target is not None:
        body[SavedTargetField.ID.value] = None
    return body


def _inconclusive_result(metric_name: str, exc: Exception) -> MetricResult:
    from rhesis.sdk.models.base import ModelCallRefused

    if isinstance(exc, ModelCallRefused):
        reason = f"Metric '{metric_name}' was not evaluated: {exc}"
    else:
        reason = (
            f"Metric '{metric_name}' failed: the evaluation model could not "
            "produce structured output required by this metric. Consider using "
            "a more capable model for metric evaluation."
        )
    return MetricResult(
        score=None,
        details={
            "reason": reason,
            "is_successful": None,
            "inconclusive": True,
            "error_type": type(exc).__name__,
        },
    )


_PASSTHROUGH_EXCEPTIONS = (
    ConnectionError,
    TimeoutError,
    OSError,
    KeyboardInterrupt,
    asyncio.CancelledError,
)


def _is_throttled(exc: Exception) -> bool:
    """A refusal that clears within seconds: re-raised so the caller's retry handles it."""
    from rhesis.sdk.models.base import ModelCallThrottled

    return isinstance(exc, ModelCallThrottled)


def resilient_evaluation(func: Callable) -> Callable:
    """Catch evaluation errors and return an inconclusive MetricResult.

    Transient/infrastructure exceptions (ConnectionError, TimeoutError,
    OSError), asyncio.CancelledError, and KeyboardInterrupt are re-raised
    so that retry mechanisms (``@retry_evaluation``, backend
    ``LocalStrategy`` retries) and cancellation continue to work. Only
    non-transient evaluation failures (e.g. output parse errors) are
    converted to inconclusive results.

    Works on both sync and async methods. Expects ``self`` to have a
    ``name`` attribute (all metric classes do via ``BaseMetric``).
    """
    if inspect.iscoroutinefunction(func):

        @wraps(func)
        async def async_wrapper(self, *args: Any, **kwargs: Any) -> MetricResult:
            try:
                return await func(self, *args, **kwargs)
            except _PASSTHROUGH_EXCEPTIONS:
                raise
            except Exception as exc:
                if _is_throttled(exc):
                    raise
                logger.warning(
                    "Metric '%s' evaluation failed (%s)",
                    getattr(self, "name", func.__qualname__),
                    type(exc).__name__,
                )
                return _inconclusive_result(getattr(self, "name", func.__qualname__), exc)

        return async_wrapper
    else:

        @wraps(func)
        def sync_wrapper(self, *args: Any, **kwargs: Any) -> MetricResult:
            try:
                return func(self, *args, **kwargs)
            except _PASSTHROUGH_EXCEPTIONS:
                raise
            except Exception as exc:
                if _is_throttled(exc):
                    raise
                logger.warning(
                    "Metric '%s' evaluation failed (%s)",
                    getattr(self, "name", func.__qualname__),
                    type(exc).__name__,
                )
                return _inconclusive_result(getattr(self, "name", func.__qualname__), exc)

        return sync_wrapper


def retry_evaluation(
    max_retries: int = 3,
    retry_delay: float = 1.0,
    retry_backoff: float = 2.0,
    retry_max_delay: float = 30.0,
    retry_exceptions: tuple = (ConnectionError, TimeoutError),
) -> Callable:
    """Decorator that adds retry logic to evaluation methods."""

    def decorator(func: Callable) -> Callable:
        @wraps(func)
        def wrapper(*args: Any, **kwargs: Any) -> Any:
            @tenacity.retry(
                stop=tenacity.stop_after_attempt(max_retries),
                wait=tenacity.wait_exponential(
                    multiplier=retry_delay, exp_base=retry_backoff, max=retry_max_delay
                ),
                retry=tenacity.retry_if_exception_type(retry_exceptions),
            )
            def _execute_with_retry() -> Any:
                return func(*args, **kwargs)

            return _execute_with_retry()

        return wrapper

    return decorator
