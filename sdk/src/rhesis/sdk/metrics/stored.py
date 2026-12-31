"""``Metrics``: the metrics saved on the platform."""

import copy
import logging
from types import MethodType
from typing import Any, Dict, List, Optional

from rhesis.sdk._extras import requires_full_sdk
from rhesis.sdk.clients import Endpoints
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.metrics.arguments import evaluation_arguments
from rhesis.sdk.metrics.base import Backend, ScoreType
from rhesis.sdk.metrics.metric import Metric
from rhesis.sdk.metrics.saved_model import note_saved
from rhesis.sdk.metrics.utils import MetricConfigKey, backend_config_to_sdk_config

logger = logging.getLogger(__name__)

_NATIVE = (Backend.RHESIS, Backend.CUSTOM, None)
_FRAMEWORKS = (Backend.DEEPEVAL, Backend.GARAK)
#: Settings a framework metric may take; its factory keeps those its class knows.
_FRAMEWORK_FIELDS = ("name", "description", "threshold", "evaluation_prompt")


def type_value(lookup: Any) -> Optional[str]:
    """A ``type_lookup`` as the API embeds it, or its bare value."""
    return lookup.get("type_value") if isinstance(lookup, dict) else lookup


def _class_name(record: Dict[str, Any]) -> str:
    """A metric saved without a class is the judge its score type makes it."""
    if record.get("class_name"):
        return record["class_name"]
    by_category = record.get("score_type") == ScoreType.CATEGORICAL
    return "CategoricalJudge" if by_category else "NumericJudge"


def _load_native(record: Dict[str, Any]) -> Metric:
    from rhesis.sdk.metrics.providers.native.code_metric import CodeMetric
    from rhesis.sdk.metrics.providers.native.factory import RhesisMetricFactory
    from rhesis.sdk.metrics.providers.native.rules import FieldRule, TraceRule

    cls = RhesisMetricFactory().metric_class(_class_name(record))
    if issubclass(cls, (FieldRule, CodeMetric)):
        return cls.from_stored(record)
    config = backend_config_to_sdk_config(copy.deepcopy(record))
    if not issubclass(cls, TraceRule):
        return cls.from_dict(config)
    settings = {k: v for k, v in (record.get("config") or {}).items() if k not in MetricConfigKey}
    common = {key: config.get(key) for key in ("id", "name", "description", "target")}
    return cls(**settings, **common)


def load_runnable(record: Dict[str, Any]) -> Metric:
    """The metric a stored record describes, ready to evaluate here."""
    backend = type_value(record.get("backend_type"))
    if backend in _NATIVE:
        return _load_native(record)
    if backend not in _FRAMEWORKS:
        raise RuntimeError(
            f"Metric {record.get('name')!r} can't be evaluated here: its code runs in the "
            "application that defines it. Use it in a run instead, such as "
            "test_set.execute(endpoint, metrics=[metric])."
        )
    from rhesis.sdk.metrics.factory import MetricFactory

    settings = {key: record.get(key) for key in _FRAMEWORK_FIELDS}
    settings.update(record.get("config") or {})
    with requires_full_sdk(_class_name(record)):
        metric = MetricFactory.create(
            backend, _class_name(record), **{k: v for k, v in settings.items() if v is not None}
        )
    return _on_its_target(metric, record)


def _on_its_target(metric: Metric, record: Dict[str, Any]) -> Metric:
    """A framework metric judging what the platform has it judge: its factory drops the target,
    and some of its classes read only an input and output, not a trace."""
    metric.target = (record.get("config") or {}).get(MetricConfigKey.TARGET)
    evaluate = type(metric).evaluate
    if not hasattr(evaluate, "__wrapped__"):
        metric.evaluate = MethodType(evaluation_arguments(evaluate), metric)
    return metric


def metric_from_stored(record: Dict[str, Any]) -> Metric:
    """A stored metric as its own class. One that has none here, needs a framework (slow to
    import), or holds settings its class now refuses comes back as a plain ``Metric``: it can
    be used in runs, and ``evaluate()`` loads it or says why it can't."""
    if type_value(record.get("backend_type")) in _NATIVE:
        try:
            metric = _load_native(record)
            note_saved(metric, record)
            return metric
        except Exception as e:
            logger.debug("Metric %s is listed without its class: %s", record.get("id"), e)
    return Metric._from_stored(record)


def metrics_from_stored(records: Optional[List[Dict[str, Any]]]) -> List[Metric]:
    return [metric_from_stored(record) for record in records or []]


class Metrics(BaseCollection[Metric]):
    """The metrics saved on the platform::

        Metrics.all()
        Metrics.pull(name="Clarity")

    Each comes back as a ``Metric``, ready to use on test sets, requirements and runs.
    """

    endpoint = Endpoints.METRICS
    entity_class = Metric

    @classmethod
    def _from_api(cls, record: Dict[str, Any]) -> Metric:
        return metric_from_stored(record)
