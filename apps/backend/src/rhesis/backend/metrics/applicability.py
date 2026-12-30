"""Which metrics apply to a test, by the expectations the test carries.

A metric that can't judge a test is not applicable to it, rather than scored or failed. A
metric comparing with an expectation the test doesn't have (a judge needing a
reference answer, a trajectory metric without expected tool calls) gets a not-applicable result
saying so, as it does on a live trace, which has none. A judge can also ask for one in its
question, written ``{{ expected.response }}``.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Any, Dict, List, Mapping, Optional

from sqlalchemy import inspect as sa_inspect

from rhesis.backend.app.constants import MetricEntryKey
from rhesis.backend.app.models.metric import Metric as MetricModel
from rhesis.telemetry.constants import TestExecutionContext

# Imported by run_models, which core installs load without the SDK.
if TYPE_CHECKING:
    from rhesis.sdk.metrics import BaseMetric, Expectations

logger = logging.getLogger(__name__)

_NATIVE_BACKENDS = ("rhesis", "custom")


def stated_expectations(test: Any, contract: Optional[Dict[str, Any]] = None) -> "Expectations":
    """``TestSpec.expectations`` read from the test's columns, tolerating rows that break a
    spec rule. ``contract`` is what the goal judge reads besides."""
    from rhesis.backend.app.models.test import history_places
    from rhesis.sdk.metrics import Expectations, ReplyExpectations

    messages = [m for m in test.messages or [] if isinstance(m, dict)]
    stored = (test.expect_data or {}).get("replies") or []
    count = sum(1 for m in messages if m.get("role") == "user")
    replies = []
    for place in range(count):
        expect = stored[place] if place < len(stored) and isinstance(stored[place], dict) else {}
        # An empty expected response is none, as is an empty goal.
        replies.append(
            ReplyExpectations(
                response=expect.get("response") or None,
                tool_calls=expect.get("tool_calls"),
                context=expect.get("context") or None,
            )
        )
    simulates = getattr(test, "simulate", False)
    return Expectations.of_test(
        replies,
        scripted=not simulates,
        tool_calls=(test.expect_data or {}).get("tool_calls"),
        given=history_places(messages),
        goal=test.goal or None,
        instructions=getattr(test, "instructions", None) or None,
        restrictions=test.restrictions or None,
        contract=contract,
    )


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


def own_target(metric: Any) -> Optional[str]:
    """What the metric's own target judges (``"turn"``, ...); None when it sets none."""
    target = _stored_target(metric)
    if isinstance(target, dict):
        target = target.get("on")
    target = getattr(target, "value", target)
    return target if isinstance(target, str) and target else None


def metric_target(metric: Any) -> Optional[str]:
    """What the metric judges (``"turn"``, ``"conversation"``, ...): its own target, else its
    default; None when neither is known."""
    return own_target(metric) or default_target(metric)


def default_target(metric: Any) -> Optional[str]:
    """The target a metric with none of its own is judged on, by the rule its page shows
    (``metric_targets``): a native class's default, else a turn when an SDK metric's function
    reads the input or output, else the run. None when it must be chosen."""
    _, class_name = _backend_and_class(metric)
    try:
        from rhesis.backend.app.schemas.metric import accepted_params, metric_targets

        _, default = metric_targets(
            class_name if isinstance(class_name, str) else None,
            ground_truth_required=_compares_with_response(metric),
            accepted=accepted_params(_column(metric, "evaluation_examples")),
        )
    except ImportError:  # a core install, which runs no metric
        return None
    return default.value if default is not None else None


def _column(metric: Any, name: str) -> Any:
    if isinstance(metric, dict):
        return metric.get(name)
    if isinstance(metric, MetricModel) and name in sa_inspect(metric).unloaded:
        return None
    return getattr(metric, name, None)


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


def _compares_with_response(metric: Any) -> bool:
    """A reference-answer metric: its row or class needs the expected response."""
    cls = _builtin_class(metric)
    # A class can need one whatever its row says (DeepEval's contextual recall).
    if getattr(cls, "requires_ground_truth", False) is True:
        return True
    if isinstance(metric, dict):
        return bool(metric.get("ground_truth_required") or metric.get("requires_ground_truth"))
    if isinstance(metric, MetricModel):
        return bool(metric.ground_truth_required)
    return getattr(metric, "requires_ground_truth", False) is True


#: What a question asking for ``{{ expected }}`` needs: at least one expectation, whichever.
ANY_EXPECTATION = "expected"


def _named(metric: Any) -> List[Any]:
    """What a judge's question asks for (``Mention``)."""
    if not getattr(metric_class(metric), "TAKES_NAMES", False):
        return []
    from rhesis.sdk.metrics.mentions import mentions
    from rhesis.sdk.metrics.metric_input import MENTIONING_TEXT

    return mentions(*(_column(metric, key) for key in MENTIONING_TEXT))


def _asked_expectations(metric: Any) -> List[str]:
    """The expectations a judge's question names: ``response`` for ``{{ expected.response }}``,
    and ``ANY_EXPECTATION`` for ``{{ expected }}``."""
    names = _named(metric)
    return [n.value.removeprefix("expected.") for n in names if n.startswith("expected")]


#: The kind of step behind each value a question or an expectation can name.
_STEP_OF = {
    "tool_calls": "tool_call",
    "context": "retrieval",
    "model_calls": "model_call",
    "agents": "agent",
    "guardrails": "guardrail",
}


def named_steps(metric: Any) -> List[str]:
    """The kinds of step a judge's question reads besides its target: ``retrieval`` for
    ``{{ context }}`` or ``{{ expected.context }}``."""
    names = [name.value.removeprefix("expected.") for name in _named(metric)]
    return list(dict.fromkeys(_STEP_OF[name] for name in names if name in _STEP_OF))


def required_expectations(metric: Any) -> tuple[str, ...]:
    """The expectations the metric can't judge without: its class's, a reference answer when
    its settings need one, and those its question names."""
    required = list(getattr(metric_class(metric), "REQUIRED_EXPECTATIONS", ()))
    if not _is_code_metric(metric) and _compares_with_response(metric):
        required.append("response")
    required += _asked_expectations(metric)
    return tuple(dict.fromkeys(str(getattr(name, "value", name)) for name in required))


def _is_code_metric(metric: Any) -> bool:
    """A metric run by the application that defines it. Reading ``expectations`` sets its
    reference-answer flag, but it may read another one, or do without."""
    backend, class_name = _backend_and_class(metric)
    return backend == "sdk" or (bool(class_name) and _builtin_class(metric) is None)


def metric_needs(metric: Any) -> list[str]:
    """What a test must give for the metric to judge it: the expectations it compares with
    (``response``, ``tool_calls``; ``expected`` for any) and what else it reads from the test
    (``goal``)."""
    needs = list(required_expectations(metric))
    needs += [n for n in getattr(metric_class(metric), "TEST_NEEDS", ()) if n not in needs]
    return [str(getattr(n, "value", n)) for n in needs]


def missing_expectation(metric: Any, expectations: Optional[Expectations]) -> Optional[str]:
    """The first expectation the metric compares with that the test doesn't give, if any."""
    required = required_expectations(metric)
    return next((f for f in required if not has_expectation(expectations, f)), None)


def has_expectation(expectations: Optional[Expectations], field: str) -> bool:
    if field == ANY_EXPECTATION:
        names = (name for name in EXPECTATION_NOUNS if name != ANY_EXPECTATION)
        return any(has_expectation(expectations, name) for name in names)
    if getattr(expectations, field, None) is not None:
        return True
    # One turn's counts: a unit without its own is the metric's to report.
    replies = getattr(expectations, "replies", None) or ()
    return any(getattr(reply, field, None) is not None for reply in replies)


def lacks_what_it_needs(metric: Any, expectations: Optional[Expectations]) -> bool:
    """Whether a test leaves the metric out for lacking what it needs (a goal, for the goal
    judge). A trace outside any test (no expectations) lacks nothing."""
    needs = getattr(metric_class(metric), "TEST_NEEDS", ())
    return expectations is not None and any(not getattr(expectations, f, None) for f in needs)


def applies(metric: Any, expectations: Optional[Expectations]) -> bool:
    """Whether the metric can judge a test with these expectations."""
    return missing_expectation(metric, expectations) is None and not lacks_what_it_needs(
        metric, expectations
    )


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


#: Marks a not-applicable result left out because the trace couldn't place its turns.
NOT_JUDGED = "not_judged"

EXPECTATION_NOUNS = {
    "response": "expected response",
    "tool_calls": "expected tool calls",
    "context": "expected context",
    "goal": "goal",
    "restrictions": "restrictions",
    ANY_EXPECTATION: "expected values",
}


def not_applicable_results(
    metrics: List[Any], expectations: Optional[Expectations]
) -> Dict[str, Dict[str, Any]]:
    """Not-applicable results for the metrics left out because the test, or a live trace (no
    expectations at all), lacks an expectation they compare with, keyed by name."""
    judged = "A live trace" if expectations is None else "The test"
    results: Dict[str, Dict[str, Any]] = {}
    for metric in metrics:
        missing = missing_expectation(metric, expectations)
        if missing is None:
            continue
        noun = EXPECTATION_NOUNS.get(missing, f"expected {missing}")
        name, result = _not_applicable(
            metric, f"{judged} has no {noun}, so there is nothing to compare with."
        )
        results[name] = result
    return results


def _unreported_target(
    metric: Any, unreported: Mapping[str, str], expectations: Optional[Expectations]
) -> Optional[str]:
    """The target kind the metric compares with (a trajectory metric's tool calls) that
    the endpoint can't report, if any."""
    required = required_expectations(metric)
    if ANY_EXPECTATION in required:  # it compares with everything the test states
        required = (*required, *(f for f in _STEP_OF if has_expectation(expectations, f)))
    return next((_STEP_OF[f] for f in required if _STEP_OF.get(f) in unreported), None)


def _plural(kind: str) -> str:
    from rhesis.sdk.metrics.targets import TARGETS, TargetKind

    return TARGETS[TargetKind(kind)].noun[1]


def without_unreported(
    metrics: List[Any],
    unreported: Mapping[str, str],
    expectations: Optional[Expectations] = None,
) -> tuple[List[Any], Dict[str, Dict[str, Any]]]:
    """The metrics that can still judge the test, and a not-applicable result for each that
    compares with something the endpoint can't report (expected tool calls on an endpoint
    that maps none and sends no spans). ``unreported`` maps such a target kind to the hint
    that makes it possible. A traced endpoint that made no calls still fails the metric."""
    if not unreported:
        return list(metrics), {}
    kept: List[Any] = []
    results: Dict[str, Dict[str, Any]] = {}
    for metric in metrics:
        kind = _unreported_target(metric, unreported, expectations)
        if kind is None:
            kept.append(metric)
            continue
        name, result = _not_applicable(
            metric,
            (
                f"The endpoint can't report {_plural(kind)}, so there is nothing "
                f"to compare with. {unreported[kind]}"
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


#: Targets judged once on the whole trace, which need no turn placed.
_WHOLE_TRACE_TARGETS = ("conversation", "run")
_TURN_INDEX = TestExecutionContext.SpanAttributes.TURN_INDEX


def reads_turns(metric: Any, expectations: Optional[Expectations]) -> bool:
    """Whether the metric needs each turn's place: it judges turns, picks spans by their
    place, or holds a span to its reply's expectations."""
    target = metric_target(metric)
    if target in _WHOLE_TRACE_TARGETS:
        return False
    if target == "turn":
        return True
    stored = _stored_target(metric)
    where = stored.get("where") if isinstance(stored, dict) else None
    if any(_TURN_INDEX in str((c or {}).get("field", "")) for c in where or ()):
        return True
    return getattr(expectations, "replies", None) is not None


def without_turn_stamps(
    metrics: List[Any], expectations: Optional[Expectations], reason: str
) -> tuple[List[Any], Dict[str, Dict[str, Any]]]:
    """For a test run's trace whose turns carry no stamps: the metrics that can still judge
    it (the conversation's and the run's), and a not-judged result saying ``reason`` for
    each that needs its turns placed. Not judged counts as no verdict, never a fail."""
    kept: List[Any] = []
    results: Dict[str, Dict[str, Any]] = {}
    for metric in metrics:
        if not reads_turns(metric, expectations):
            kept.append(metric)
            continue
        name, result = _not_applicable(metric, reason)
        result[NOT_JUDGED] = True
        results[name] = result
    return kept, results


def applicable(metrics: List[Any], expectations: Optional[Expectations]) -> List[Any]:
    """The metrics that apply to a test with these expectations."""
    kept, skipped = [], []
    for metric in metrics:
        (kept if applies(metric, expectations) else skipped).append(metric)
    if skipped:
        names = [getattr(m, "name", None) or "?" for m in skipped]
        logger.debug(f"Not applicable to this test: {names}")
    return kept
