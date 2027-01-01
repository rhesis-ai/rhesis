"""Which metrics apply to a test, by their target and the expectations the test carries.

A metric that can't judge a test is not applicable to it, rather than scored or failed. A
metric judging the conversation on a single-turn test, or comparing with an expected response
on a conversation (which has none), is left out. A metric comparing with an expectation the
test doesn't have (a judge needing an expected response, a trajectory metric without expected
tool calls) gets a not-applicable result saying so, as it does on a live trace, which has none.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional

from sqlalchemy import inspect as sa_inspect

from rhesis.backend.app.constants import MetricEntryKey
from rhesis.backend.app.models.metric import Metric as MetricModel
from rhesis.backend.app.schemas.multi_turn_test_config import (
    EXPECTED_TOOL_CALLS_KEY,
    EXPECTED_TOOL_CALLS_PER_TURN_KEY,
)

# Imported by run_models, which core installs load without the SDK.
if TYPE_CHECKING:
    from rhesis.sdk.metrics import BaseMetric, Expectations

logger = logging.getLogger(__name__)

#: Metrics that read the tool calls without comparing them with expected ones.
TOOL_CALLS_CLASS_NAMES = {"DeepEvalToolUse"}
_NATIVE_BACKENDS = ("rhesis", "custom")


def expected_tool_calls(test_configuration: Any) -> Optional[List[dict]]:
    """A test's expected tool calls, or None when the test doesn't say."""
    if not isinstance(test_configuration, dict):
        return None
    return test_configuration.get(EXPECTED_TOOL_CALLS_KEY)


def expected_tool_calls_per_turn(test_configuration: Any) -> Optional[List[Optional[List[dict]]]]:
    """A multi-turn test's expected tool calls turn by turn, or None when it doesn't say."""
    if not isinstance(test_configuration, dict):
        return None
    return test_configuration.get(EXPECTED_TOOL_CALLS_PER_TURN_KEY)


def _backend_and_class(metric: Any) -> tuple:
    """The metric's backend, or None when a Metric row hasn't loaded it (rows are often read
    with lazy loads refused), and its class name."""
    if isinstance(metric, dict):
        return metric.get("backend") or metric.get("backend_type"), metric.get("class_name")
    class_name = getattr(metric, "class_name", None)
    if isinstance(metric, MetricModel):
        if "backend_type" in sa_inspect(metric).unloaded:
            return None, class_name
        return (metric.backend_type.type_value if metric.backend_type else "rhesis"), class_name
    backend = getattr(metric, "backend", None)
    return getattr(backend, "value", backend), class_name


def metric_class(metric: Any) -> Optional[type[BaseMetric]]:
    """The SDK class a Metric row, MetricConfig or config dict builds, when it is a native one.

    A row whose backend isn't loaded is matched by class name, which native classes don't
    share with other backends'.
    """
    backend, class_name = _backend_and_class(metric)
    if (backend is not None and backend not in _NATIVE_BACKENDS) or not class_name:
        return None
    try:
        from rhesis.sdk.metrics.providers.native.factory import RhesisMetricFactory
    except ImportError:  # a core install, which runs no native metric
        return None

    factory = RhesisMetricFactory()
    if class_name not in factory.list_supported_metrics():
        return None
    return factory.metric_class(class_name)


def needs_model(metric: Any) -> bool:
    cls = metric_class(metric)
    return getattr(cls, "REQUIRES_MODEL", True)


def _stored_target(metric: Any) -> Any:
    if isinstance(metric, dict):
        return metric.get("target") or (metric.get("config") or {}).get("target")
    if isinstance(metric, MetricModel):
        if "config" in sa_inspect(metric).unloaded:
            return None
        return (metric.config or {}).get("target")
    return getattr(metric, "target", None)


def metric_target(metric: Any) -> Optional[str]:
    """What the metric judges (``"turn"``, ``"conversation"``, ...): its own target, else its
    class's default; None when neither is known."""
    target = _stored_target(metric)
    if isinstance(target, dict):
        target = target.get("on")
    target = getattr(target, "value", target)
    if isinstance(target, str) and target:
        return target
    cls = _builtin_class(metric)
    if cls is None:
        return None
    from rhesis.sdk.metrics.targets import default_target

    default = default_target(cls)
    return default.value if default is not None else None


def _builtin_class(metric: Any) -> Any:
    """The native or DeepEval class a metric is built from, or None."""
    _, class_name = _backend_and_class(metric)
    if not isinstance(class_name, str):
        return None
    try:
        from rhesis.backend.app.schemas.metric import builtin_metric_class

        return builtin_metric_class(class_name)
    except ImportError:  # a core install, which runs no metric
        return None


def _named(metric: Any) -> tuple[str, ...]:
    try:
        from rhesis.backend.app.schemas.metric import named_expectations
    except ImportError:  # a core install, which runs no metric
        return ()
    return named_expectations(metric)


def _compares_with_response(metric: Any) -> bool:
    cls = _builtin_class(metric)
    if "response" in _named(metric) or "response" in getattr(cls, "REQUIRED_EXPECTATIONS", ()):
        return True
    # A class can compare with one whatever its row says (DeepEval's contextual recall).
    if getattr(cls, "requires_ground_truth", False) is True:
        return True
    if isinstance(metric, dict):
        return bool(metric.get("ground_truth_required") or metric.get("requires_ground_truth"))
    if isinstance(metric, MetricModel):
        return bool(metric.ground_truth_required)
    return getattr(metric, "requires_ground_truth", False) is True


def misfit_reason(metric: Any, conversation: bool) -> Optional[str]:
    """Why the metric can't judge a conversation (``conversation``) or a single turn,
    whatever the test expects; None when it can."""
    if conversation:
        if _compares_with_response(metric):
            return "It compares with an expected response, and a conversation has none."
        return None
    if metric_target(metric) == "conversation":
        return "It judges a whole conversation, and these tests are single-turn."
    return None


def fits(metric: Any, conversation: bool) -> bool:
    """Whether the metric can judge a conversation (``conversation``) or a single turn,
    whatever the test expects."""
    return misfit_reason(metric, conversation) is None


def required_expectations(metric: Any) -> tuple[str, ...]:
    """The expectations the metric can't judge without: its class's, those its texts name, and
    an expected response when its settings need one."""
    required = (*getattr(metric_class(metric), "REQUIRED_EXPECTATIONS", ()), *_named(metric))
    if "response" in required or _is_code_metric(metric) or not _compares_with_response(metric):
        return required
    return (*required, "response")


def _is_code_metric(metric: Any) -> bool:
    """A metric run by the application that defines it. Reading ``expectations`` sets its
    reference-answer flag, but it may read another one, or do without."""
    backend, class_name = _backend_and_class(metric)
    return backend == "sdk" or (bool(class_name) and _builtin_class(metric) is None)


def missing_expectation(metric: Any, expectations: Optional[Expectations]) -> Optional[str]:
    """The first expectation the metric compares with that the test doesn't give, if any."""
    required = required_expectations(metric)
    return next((f for f in required if not _has_expectation(expectations, f)), None)


def _has_expectation(expectations: Optional[Expectations], field: str) -> bool:
    if getattr(expectations, field, None) is not None:
        return True
    # Calls expected turn by turn count: a turn or run without its own is the metric's to report.
    per_turn = getattr(expectations, "tool_calls_per_turn", None) if field == "tool_calls" else None
    return any(calls is not None for calls in per_turn or ())


def applies(metric: Any, expectations: Optional[Expectations], conversation: bool = False) -> bool:
    """Whether the metric can judge a test with these expectations; ``conversation`` says
    whether the test is one."""
    if missing_expectation(metric, expectations) is not None:
        return False
    return fits(metric, conversation)


def _not_applicable(metric: Any, reason: str) -> tuple[str, Dict[str, Any]]:
    """The metric's result key and a not-applicable result saying ``reason``."""
    from rhesis.backend.metrics.result_builder import MetricResultBuilder

    name = getattr(metric, "name", None) or getattr(metric, "class_name", None) or "metric"
    backend = getattr(metric, "backend", None)
    extra = {"not_applicable": True, MetricEntryKey.TARGET.value: metric_target(metric)}
    if metric_id := getattr(metric, "id", None):
        extra[MetricEntryKey.METRIC_ID.value] = str(metric_id)
    return name, MetricResultBuilder.success(
        score=None,
        reason=reason,
        is_successful=None,
        backend=str(getattr(backend, "value", backend) or "rhesis"),
        name=name,
        class_name=getattr(metric, "class_name", None) or "",
        extra=extra,
    )


_EXPECTATION_NOUNS = {"response": "expected response", "tool_calls": "expected tool calls"}


def not_applicable_results(
    metrics: List[Any], expectations: Optional[Expectations], conversation: bool = False
) -> Dict[str, Dict[str, Any]]:
    """Not-applicable results for the metrics left out only because the test, or a live trace
    (no expectations at all), lacks an expectation they compare with, keyed by name. A metric
    left out for its target stays out."""
    judged = "A live trace" if expectations is None else "The test"
    results: Dict[str, Dict[str, Any]] = {}
    for metric in metrics:
        missing = missing_expectation(metric, expectations)
        if missing is None or not fits(metric, conversation):
            continue
        noun = _EXPECTATION_NOUNS.get(missing, f"expected {missing}")
        name, result = _not_applicable(
            metric, f"{judged} has no {noun}, so there is nothing to compare with."
        )
        results[name] = result
    return results


def _unreported_target(metric: Any, unreported: Mapping[str, str]) -> Optional[str]:
    """The target kind the metric reads (a trajectory metric's tool calls) that the endpoint
    can't report, if any."""
    from rhesis.sdk.metrics.targets import ExpectationName, TargetKind

    if _backend_and_class(metric)[1] in TOOL_CALLS_CLASS_NAMES:
        return TargetKind.TOOL_CALL.value if TargetKind.TOOL_CALL.value in unreported else None
    by_expectation = {ExpectationName.TOOL_CALLS.value: TargetKind.TOOL_CALL.value}
    required = required_expectations(metric)
    return next((by_expectation[f] for f in required if by_expectation.get(f) in unreported), None)


def _plural(kind: str) -> str:
    from rhesis.sdk.metrics.targets import TARGETS, TargetKind

    return TARGETS[TargetKind(kind)].noun[1]


def without_unreported(
    metrics: List[Any], unreported: Mapping[str, str]
) -> tuple[List[Any], Dict[str, Dict[str, Any]]]:
    """The metrics that can still judge the test, and a not-applicable result for each that
    reads something the endpoint can't report (expected tool calls on an endpoint
    that maps none and sends no spans). ``unreported`` maps such a target kind to the hint
    that makes it possible. A traced endpoint that made no calls still fails the metric."""
    if not unreported:
        return list(metrics), {}
    kept: List[Any] = []
    results: Dict[str, Dict[str, Any]] = {}
    for metric in metrics:
        kind = _unreported_target(metric, unreported)
        if kind is None:
            kept.append(metric)
            continue
        name, result = _not_applicable(
            metric,
            (
                f"The endpoint can't report {_plural(kind)}, so there is nothing "
                f"to judge. {unreported[kind]}"
            ),
        )
        results[name] = result
    return kept, results


_NO_TEXT_REASON = (
    "The trace recorded no input or output, so there is nothing to judge. Call the endpoint "
    "through Rhesis, or record its input and output on the root span "
    "(rhesis.conversation.input and rhesis.conversation.output)."
)
# Targets whose text is the turn's or the whole trace's, not a span's own.
_WHOLE_TURN_TARGETS = (None, "turn", "run", "conversation")


def without_text(metrics: List[Any]) -> tuple[List[Any], Dict[str, Dict[str, Any]]]:
    """For a trace with no input or output: the metrics that can still judge it, and a
    not-applicable result for each model metric that would read the missing text. Rules and
    metrics on a span (each tool call, each retrieval) read their own values and still run."""
    kept: List[Any] = []
    results: Dict[str, Dict[str, Any]] = {}
    for metric in metrics:
        if not (needs_model(metric) and metric_target(metric) in _WHOLE_TURN_TARGETS):
            kept.append(metric)
            continue
        name, result = _not_applicable(metric, _NO_TEXT_REASON)
        results[name] = result
    return kept, results


def applicable(
    metrics: List[Any], expectations: Optional[Expectations], conversation: bool = False
) -> List[Any]:
    """The metrics that apply to a test with these expectations."""
    kept, skipped = [], []
    for metric in metrics:
        (kept if applies(metric, expectations, conversation) else skipped).append(metric)
    if skipped:
        names = [getattr(m, "name", None) or "?" for m in skipped]
        kind = "conversation" if conversation else "single-turn test"
        logger.debug(f"Not applicable to this {kind}: {names}")
    return kept
