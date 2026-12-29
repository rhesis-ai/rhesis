"""``Metric``: what every metric is, and how to create one of your own."""

import inspect
from abc import ABCMeta
from typing import TYPE_CHECKING, Any, Dict, List, Optional, Union

from rhesis.sdk.clients import APIClient, Endpoints, HTTPStatus, Methods

if TYPE_CHECKING:
    from rhesis.sdk.metrics.base import MetricResult
    from rhesis.sdk.metrics.constants import ThresholdOperator
    from rhesis.sdk.metrics.providers.native.configs import JudgeInput


class _MetricMeta(ABCMeta):
    """Makes ``Metric(...)`` build the kind of metric its settings describe, as ``Path(...)``
    builds a ``PosixPath``. Subclasses are created as usual."""

    def __call__(cls, *args, **kwargs):
        if cls is not Metric:
            metric = super().__call__(*args, **kwargs)
            from rhesis.sdk.metrics.base import MetricConfig
            from rhesis.sdk.metrics.utils import remember_settings

            config = getattr(metric, "config", None)
            if isinstance(config, MetricConfig):
                if "explanation" not in vars(metric):
                    metric.explanation = config.explanation
                remember_settings(metric)
            return metric
        # Imported on use: it reads the constants, whose module needs this one.
        from rhesis.sdk.metrics.metric_input import check_names

        check_names(args, kwargs, cls.__signature__.parameters)
        return _create({key: value for key, value in kwargs.items() if not _left_out(value)})

    @property
    def __signature__(cls) -> inspect.Signature:
        # Without it, help() and editors would show __call__'s (*args, **kwargs).
        signature = inspect.signature(cls.__init__)
        return signature.replace(parameters=list(signature.parameters.values())[1:])


def _left_out(value: Any) -> bool:
    """None, or the empty list ``MetricSynthesizer`` gives for a setting it doesn't use."""
    return value is None or (isinstance(value, list) and not value)


def _create(settings: Dict[str, Any]) -> "Metric":
    from rhesis.sdk.metrics.metric_input import answers_by_category, check_settings
    from rhesis.sdk.metrics.utils import set_explanation

    check_settings(settings)
    settings.pop("score_type", None)
    explanation = settings.pop("explanation", None)
    metric = _judge(settings, by_category=answers_by_category(settings))
    set_explanation(metric, explanation)
    return metric


def _judge(settings: Dict[str, Any], by_category: bool) -> "Metric":
    if by_category:
        from rhesis.sdk.metrics.providers.native.categorical_judge import CategoricalJudge

        settings["categories"] = list(settings["categories"])
        if not isinstance(settings["passing_categories"], str):
            settings["passing_categories"] = list(settings["passing_categories"])
        return CategoricalJudge(**settings)
    from rhesis.sdk.metrics.base import MetricType
    from rhesis.sdk.metrics.providers.native.numeric_judge import NumericJudge

    return NumericJudge(metric_type=MetricType.CUSTOM_PROMPT, **settings)


class Metric(metaclass=_MetricMeta):
    """A metric: something that judges what an AI application did.

    Create your own by describing what to judge and how to answer::

        clarity = Metric(
            name="Clarity",
            evaluation_prompt="Is the answer easy to understand?",
            categories=["clear", "unclear"],
            passing_categories=["clear"],
        )
        clarity.evaluate(input="...", output="...")
        clarity.push()

    For a score instead of a category, give ``min_score``, ``max_score`` and ``threshold``.
    To judge a whole test at once, add ``target="conversation"``.

    Ready-made metrics, such as ``GoalAchievementJudge``, are metrics too. Find the ones
    saved on the platform with ``Metrics``.
    """

    id: Optional[str] = None
    name: Optional[str] = None
    description: Optional[str] = None
    class_name: Optional[str] = None
    explanation: Optional[str] = None
    #: The model saved with it, which judges in runs on the platform. None for the default.
    model_id: Optional[str] = None
    # Its name and model on the platform, once saved there.
    _saved: tuple = (None, None)

    # Never runs: ``Metric(...)`` builds a subclass, which has its own. It declares what
    # ``Metric(...)`` takes.
    def __init__(
        self,
        *,
        name: str,
        evaluation_prompt: str,
        categories: Optional[List[str]] = None,
        passing_categories: Optional[Union[str, List[str]]] = None,
        min_score: Optional[float] = None,
        max_score: Optional[float] = None,
        threshold: Optional[float] = None,
        threshold_operator: Optional[Union["ThresholdOperator", str]] = None,
        description: Optional[str] = None,
        evaluation_steps: Optional[str] = None,
        reasoning: Optional[str] = None,
        evaluation_examples: Optional[str] = None,
        explanation: Optional[str] = None,
        score_type: Optional[str] = None,
        target: Any = None,
        judge_input: Optional[Union["JudgeInput", str]] = None,
        trace_text_max_chars: Optional[int] = None,
        requires_ground_truth: Optional[bool] = None,
        model: Any = None,
    ):
        """
        Args:
            name: The metric's name.
            evaluation_prompt: What to judge. Write ``{{ expected.response }}`` to compare
                with the test's expected response, ``{{ expected.tool_calls }}`` for its
                expected tool calls, or ``{{ expected }}`` for everything it expects. A test
                without it leaves the metric out. See ``rhesis.sdk.metrics.mentions``.
            categories: The answers it can give, at least two.
            passing_categories: The answers that pass.
            min_score: The lowest score it can give, 0 by default.
            max_score: The highest score it can give, 1 by default.
            threshold: The score to compare with, halfway by default.
            threshold_operator: How to compare the score with it, ``>=`` by default.
            description: What the metric is for.
            evaluation_steps: The steps to judge by.
            reasoning: How to reason about the answer.
            evaluation_examples: Examples of good judgements.
            explanation: What a pass or a fail means for the reader.
            score_type: Not needed, as the settings say it. Accepted so that a metric from
                ``MetricSynthesizer`` can be given as it is, and checked against them.
            target: What it judges, such as ``"turn"`` (the default) or ``"conversation"``.
            judge_input: What it reads: ``"input_output"`` (the default) or ``"trace"``.
            trace_text_max_chars: The most characters of trace text it reads.
            requires_ground_truth: True when it judges only tests with a reference answer.
            model: The model that judges. One saved on the platform, from
                ``Models.pull(name=...)``, is saved with the metric and judges in runs too. A
                name such as ``"openai/gpt-4o"`` judges only with ``evaluate()``.
        """

    def __repr__(self) -> str:
        return f"Metric(name={self.name!r}, class_name={self.class_name!r}, id={self.id!r})"

    def __setattr__(self, key: str, value: Any) -> None:
        if type(self) is Metric:
            raise AttributeError(
                f"Metric {self.name!r} can't be changed from the SDK. Change it on the platform."
            )
        if "_remembered" in vars(self) and not key.startswith("_") and not hasattr(self, key):
            _refuse_unknown_setting(self, key)
        if key == "model" and "_remembered" in vars(self):
            value = _model_to_set(self, value)
        super().__setattr__(key, value)

    @classmethod
    def from_dict(cls, config: Dict[str, Any]) -> "Metric":
        """A judge again from what its ``to_dict()`` returned."""
        if cls is not Metric:
            if not hasattr(super(), "from_dict"):
                raise NotImplementedError(f"{cls.__name__} can't be loaded with from_dict()")
            return super().from_dict(config)
        from rhesis.sdk.metrics.providers.native.factory import RhesisMetricFactory

        factory = RhesisMetricFactory()
        class_name = config.get("class_name")
        if class_name not in factory.list_supported_metrics():
            raise ValueError(
                f"class_name {class_name!r} is not one from_dict() can load. Give it what a "
                "metric's to_dict() returned; to create a metric, use Metric(...)."
            )
        return factory.metric_class(class_name).from_dict(config)

    @classmethod
    def _from_stored(cls, record: Dict[str, Any]) -> "Metric":
        """A stored metric that has no class of its own to load here."""
        from rhesis.sdk.metrics.stored import type_value

        metric = object.__new__(Metric)
        fields = ("name", "description", "class_name", "explanation", "score_type")
        # Through vars(), as such a metric refuses changes.
        vars(metric).update(
            {field: record.get(field) for field in fields},
            _record=record,
            _runnable=None,
            id=str(record["id"]) if record.get("id") else None,
            backend=type_value(record.get("backend_type")),
            metric_type=type_value(record.get("metric_type")),
            target=(record.get("config") or {}).get("target"),
            model_id=str(record["model_id"]) if record.get("model_id") else None,
        )
        return metric

    def _load(self) -> "Metric":
        if self._runnable is None:
            from rhesis.sdk.metrics.stored import load_runnable

            vars(self)["_runnable"] = load_runnable(self._record)
        return self._runnable

    def evaluate(self, *args: Any, **kwargs: Any) -> "MetricResult":
        """Judge here, on this machine."""
        return self._load().evaluate(*args, **kwargs)

    async def a_evaluate(self, *args: Any, **kwargs: Any) -> "MetricResult":
        """``evaluate`` for async code."""
        return await self._load().a_evaluate(*args, **kwargs)

    def get_annotations(self):
        """Every judgement people have left about this metric.

        Two kinds come back, told apart by the parent they hang off. A judgement
        on this metric within a test result or trace says the metric got that one
        case wrong. A metric tuning judgement, on a ``Test``, is someone assessing
        what the metric said about a tuning case, which is the feedback that
        drives improving it.

        Resolved by id where this metric has one, falling back to its name for a
        metric that has not been pushed yet.
        """
        from rhesis.sdk.entities.annotation import Annotations

        identifier = self.id or getattr(self, "name", None)
        if not identifier:
            raise ValueError("Metric must have an id or a name to get annotations")
        return Annotations.for_metric(str(identifier))

    def push(self, overwrite: bool = False) -> None:
        """Save the metric, with any settings changed since it was created.

        A ValueError says when another metric has its name. ``overwrite=True`` replaces that
        one's settings with this one's, so that a script can be run again.
        """
        if not _can_push(self):
            raise NotImplementedError(
                f"{self.class_name or type(self).__name__} metrics can't be saved from the SDK. "
                "Create or change them on the platform."
            )
        super().push(overwrite=overwrite)

    def delete(self) -> bool:
        """Delete the metric from the platform. False when it is already gone."""
        import requests

        client = APIClient()
        try:
            client.send_request(Endpoints.METRICS, Methods.DELETE, url_params=saved_metric_id(self))
        except requests.exceptions.HTTPError as e:
            if e.response.status_code in (HTTPStatus.NOT_FOUND, HTTPStatus.GONE):
                return False
            raise
        return True


#: What ``Metric(...)`` takes.
METRIC_SETTINGS = frozenset(Metric.__signature__.parameters)


def _is_ours(metric: Metric) -> bool:
    return type(metric).__module__.startswith("rhesis.sdk.")


def _refuse_unknown_setting(metric: Metric, key: str) -> None:
    """Python would set it, and saving would leave it out without a word. A class of your own
    may set what it likes."""
    from rhesis.sdk.metrics.metric_input import did_you_mean

    if not _is_ours(metric):
        return
    if key in METRIC_SETTINGS:
        raise AttributeError(
            f"Metric {metric.name!r} has no {key}. A metric keeps the way it answers; create "
            "a new one to answer with categories or a score instead."
        )
    if hint := did_you_mean(key, METRIC_SETTINGS):
        raise AttributeError(f"Metric has no setting {key!r}.{hint}")


def _model_to_set(metric: Metric, model: Any) -> Any:
    from rhesis.sdk.entities.model import Model
    from rhesis.sdk.metrics.base import BaseLLM, resolve_metric_model

    if not getattr(metric, "REQUIRES_MODEL", True):
        return model
    if model is None:  # back to the default model, on the platform too
        metric.model_id = None
    if not isinstance(model, Model) and not _is_ours(metric):
        return model
    return resolve_metric_model(
        model, metric.name, getattr(metric, "SUPPORTED_MODEL_TYPES", (BaseLLM,))
    )


def _can_push(metric: Metric) -> bool:
    return any("push" in vars(cls) for cls in type(metric).__mro__ if cls is not Metric)


def saved_metric_id(metric: Metric) -> str:
    """The metric's id on the platform, or a ValueError when it was never saved."""
    if not metric.id:
        how = (
            "Call push() on it first."
            if _can_push(metric)
            else "Create it on the platform and find it with Metrics.pull()."
        )
        raise ValueError(f"Metric {metric.name!r} is not saved yet. {how}")
    return str(metric.id)
