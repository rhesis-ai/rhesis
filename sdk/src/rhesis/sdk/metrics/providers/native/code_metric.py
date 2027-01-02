"""``CodeMetric``: a metric that is a Python function, stored and run on the platform.

The platform runs the code in a sandbox. The SDK never does: stored code may be a colleague's.
"""

import ast
import asyncio
import contextvars
import json
from concurrent.futures import ThreadPoolExecutor
from functools import partial
from typing import Any, Callable, Dict, List, Optional

from rhesis.sdk.entities.base_entity import handle_http_errors
from rhesis.sdk.entities.trace import _REPORTED, _SPAN_SOURCE, Span, Trace
from rhesis.sdk.metrics.arguments import (
    EVALUATION_PARAMETERS,
    REPLACED_PARAMETERS,
    evaluation_arguments,
)
from rhesis.sdk.metrics.base import BaseMetric, MetricConfig, MetricResult, MetricType, ScoreType
from rhesis.sdk.metrics.conditions import span_status
from rhesis.sdk.metrics.expectations import Expectations, ExpectationsLike
from rhesis.sdk.metrics.providers.native.serialization import fetch_metric, save_metric
from rhesis.sdk.metrics.saved_model import note_saved
from rhesis.sdk.metrics.saved_targets import SavedTargetReference
from rhesis.sdk.metrics.targets import ResultKey, check_target
from rhesis.sdk.metrics.utils import (
    MetricConfigKey,
    SavedTargetField,
    metric_push_body,
    set_explanation,
)

#: Where a code metric keeps its code in the metric's ``config``.
CODE_KEY = "code"
#: What the runner accepts (``apps/code-runner/.../limits.py``).
MAX_CODE_BYTES = 20_000
ENTRY_POINT = "evaluate"

#: Each call waits on the runner; its own threads keep that wait off the shared pool, which
#: also reads traces and runs other metrics.
_CODE_THREADS = ThreadPoolExecutor(max_workers=16, thread_name_prefix="code-metric")

#: Runs code on one unit and returns the runner's result for it.
RunCode = Callable[[str, Dict[str, Any]], Dict[str, Any]]


class CodeMetric(BaseMetric):
    """A metric that is a Python function called ``evaluate``.

        CodeMetric(
            name="Has sources",
            code='''
        def evaluate(output, trace):
            return "http" in output and len(trace.context) > 0
        ''',
        ).push()

    ``evaluate`` declares any of ``input``, ``output``, ``trace`` and ``expectations``, and
    returns True (passed) or False (failed), or a dict with that as ``score`` and optionally
    ``reason`` and ``details``. The platform runs it, with the standard library and a few pure
    Python packages, in test runs and on traces. For code that needs your own packages or
    services, use ``@metric``.
    """

    REQUIRES_MODEL = False
    METRIC_TYPE = MetricType.CODE
    MODEL_CALLS_PER_UNIT = 0

    #: Set by the platform. Without it the metric can be saved but not evaluated.
    run_code: Optional[RunCode] = None

    def __init__(
        self,
        code: str,
        name: Optional[str] = None,
        description: Optional[str] = None,
        target: Any = None,
        id: Optional[str] = None,
        **kwargs: Any,
    ):
        self.code = code
        self.config = MetricConfig(
            class_name=type(self).__name__,
            backend="rhesis",
            name=name,
            description=description,
            score_type=ScoreType.NUMERIC,
            min_score=0.0,
            max_score=1.0,
            threshold=1.0,
            threshold_operator=">=",
            metric_type=self.METRIC_TYPE,
            target=target,
            id=id,
        )
        super().__init__(self.config)

    def set_model(self, model: Any) -> Any:
        """No model is used, so none is built."""
        return None

    @classmethod
    def validate_config(cls, config: Dict[str, Any]) -> Dict[str, Any]:
        unknown = set(config) - {CODE_KEY}
        if unknown:
            raise ValueError(f"Unknown settings: {', '.join(sorted(unknown))}")
        check_code(config.get(CODE_KEY))
        return config

    @handle_http_errors
    def push(self, overwrite: bool = False) -> None:
        """Save the metric, after the checks the API makes on save. ``overwrite=True``
        replaces the stored metric with this name, if there is one."""
        save_metric(self, self._push_body, overwrite)

    def _push_body(self, config: MetricConfig, updating: bool) -> Dict[str, Any]:
        settings = self.validate_config({CODE_KEY: self.code})
        if config.target is not None:
            check_target(self, config.target)
        body = metric_push_body(config, updating)
        return {**body, "config": {**settings, **body.get("config", {})}}

    @classmethod
    def pull(cls, name: Optional[str] = None, nano_id: Optional[str] = None) -> "CodeMetric":
        """The stored code metric with this name or nano_id."""
        record = fetch_metric(cls.__name__, name=name, nano_id=nano_id)
        metric = cls.from_stored(record)
        note_saved(metric, record)
        return metric

    @classmethod
    def from_stored(cls, metric: Dict[str, Any]) -> "CodeMetric":
        """A code metric from a stored one as the API returns it."""
        settings = metric.get("config") or {}
        target = settings.get(MetricConfigKey.TARGET)
        reference = metric.get(SavedTargetField.REFERENCE)
        if reference:
            target = SavedTargetReference.from_metric(reference, target)
        found = cls(
            code=settings.get(CODE_KEY, ""),
            name=metric.get("name"),
            description=metric.get("description"),
            target=target,
            id=str(metric["id"]) if metric.get("id") else None,
        )
        set_explanation(found, metric.get("explanation"))
        return found

    async def a_evaluate(self, *args: Any, **kwargs: Any) -> MetricResult:
        # Context copied, as asyncio.to_thread does: the call reads the run's time budget.
        context = contextvars.copy_context()
        call = partial(context.run, self.evaluate, *args, **kwargs)
        return await asyncio.get_running_loop().run_in_executor(_CODE_THREADS, call)

    @evaluation_arguments
    def evaluate(
        self,
        input: Optional[Any] = None,
        output: Optional[Any] = None,
        trace: Optional[Trace] = None,
        expectations: ExpectationsLike = None,
    ) -> MetricResult:
        if self.run_code is None:
            raise RuntimeError(
                f"Metric {self.name!r} runs on the platform only, because its code runs in a "
                "sandbox there. Push it and use it in a run, such as "
                "test_set.execute(endpoint, metrics=[metric]). For code that runs on your "
                "machine, use @metric."
            )
        return code_result(self.run_code(self.code, code_unit(input, output, trace, expectations)))


def check_code(code: Any) -> None:
    """Refuse (ValueError) code that could never run. It is read, never executed."""
    if not isinstance(code, str) or not code.strip():
        raise ValueError("code is required: a Python function called evaluate")
    if len(code.encode("utf-8", "replace")) > MAX_CODE_BYTES:
        raise ValueError(f"code can be at most {MAX_CODE_BYTES:,} bytes")
    try:
        module = ast.parse(code)
    except SyntaxError as e:
        where = f"line {e.lineno}: " if e.lineno else ""  # none for a null byte
        raise ValueError(f"{where}{e.msg}") from None
    except (ValueError, RecursionError, MemoryError) as e:
        raise ValueError(f"code can't be read: {e or type(e).__name__}") from None

    functions = [
        node
        for node in module.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == ENTRY_POINT
    ]
    if not functions:
        raise ValueError(f"code must define a function called {ENTRY_POINT}")
    evaluate = functions[-1]
    if isinstance(evaluate, ast.AsyncFunctionDef):
        raise ValueError(f"line {evaluate.lineno}: {ENTRY_POINT} can't be async")
    _check_parameters(evaluate)


def _check_parameters(evaluate: ast.FunctionDef) -> None:
    allowed = ", ".join(EVALUATION_PARAMETERS)
    arguments = evaluate.args
    if arguments.posonlyargs or arguments.vararg or arguments.kwarg:
        raise ValueError(
            f"line {evaluate.lineno}: {ENTRY_POINT} takes plain parameters only: {allowed}"
        )
    names = [argument.arg for argument in (*arguments.args, *arguments.kwonlyargs)]
    if not names:
        raise ValueError(f"line {evaluate.lineno}: {ENTRY_POINT} must take any of: {allowed}")
    for name in names:
        if name in EVALUATION_PARAMETERS:
            continue
        instead = REPLACED_PARAMETERS.get(name, "").removesuffix("()")
        hint = f" Read {instead} instead." if instead else ""
        raise ValueError(
            f"line {evaluate.lineno}: {ENTRY_POINT} can't take '{name}'.{hint} Allowed: {allowed}"
        )


def code_unit(
    input: Any, output: Any, trace: Optional[Trace], expectations: Optional[Expectations]
) -> Dict[str, Any]:
    """What ``evaluate`` receives for one unit, as plain JSON data. Every field is always
    there, null when it has no value, so code can read ``expectations.response`` anywhere."""
    unit = {
        "input": input,
        "output": output,
        "trace": _trace_data(trace) if trace is not None else None,
        "expectations": (expectations or Expectations()).model_dump(mode="json"),
    }
    return json.loads(json.dumps(unit, default=str))


def _trace_data(trace: Trace) -> Dict[str, Any]:
    return {
        "trace_id": trace.trace_id,
        "input": trace.input,
        "output": trace.output,
        "context": trace.context,
        "tool_calls": trace.tool_calls,
        "metadata": trace.metadata,
        "messages": [
            message if isinstance(message, dict) else message.model_dump(mode="json")
            for message in trace.messages().messages
        ],
        "spans": _spans_data(trace.root_spans),
    }


def _spans_data(roots: List[Span]) -> List[Dict[str, Any]]:
    """Every span, parents before children, each naming its parent."""
    found: List[Dict[str, Any]] = []
    stack = [(root, None) for root in reversed(roots)]
    while stack:
        span, parent_id = stack.pop()
        reported = span.attributes.get(_SPAN_SOURCE) == _REPORTED
        found.append(
            {
                "span_id": span.span_id,
                "parent_id": parent_id,
                "name": span.span_name,
                "kind": span.kind,
                "tool_name": span.tool_name,
                "model_name": span.model_name,
                "input": span.input,
                "output": span.output,
                "start_time": span.start_time,
                "end_time": span.end_time,
                "duration_ms": span.duration_ms,
                "cost_usd": span.cost_usd,
                # A reported span carries no status.
                "status": None if reported else span_status(span.status_code).value,
                "status_message": span.status_message,
                "attributes": span.attributes,
                "events": span.events,
            }
        )
        stack.extend((child, span.span_id) for child in reversed(span.children))
    return found


def code_result(result: Dict[str, Any]) -> MetricResult:
    """The runner's result for one unit as a ``MetricResult``; anything but True or False is
    an error, never a pass or a fail. The runner sends them as 1 and 0."""
    if result.get("status") != "ok":
        return _error_result(result.get("error") or {})
    score = result.get("score")
    if score not in (0, 1):
        return _error_result(
            {
                "type": "ValueError",
                "message": f"{ENTRY_POINT} must return True or False, not {score}. "
                "Compare it in the code, such as `return score >= 0.8`",
            }
        )
    passed = bool(score)
    reason = result.get("reason") or f"{ENTRY_POINT} returned {passed}."
    details = {ResultKey.IS_SUCCESSFUL: passed, ResultKey.REASON: reason}
    if result.get("details") is not None:
        details[ResultKey.DETAILS] = result["details"]
    return MetricResult(score=float(score), details=details)


def _error_result(error: Dict[str, Any]) -> MetricResult:
    kind, message = error.get("type") or "Error", error.get("message") or "The code failed"
    where = f" (line {error['line']})" if error.get("line") else ""
    text = f"{kind}: {message}{where}"
    return MetricResult(
        score=None,
        details={ResultKey.ERROR: text, ResultKey.REASON: text, "exception_type": kind},
    )
