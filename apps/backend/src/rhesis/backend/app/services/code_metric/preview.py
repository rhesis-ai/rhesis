"""Run a metric's code on a few units of the project's latest traces, before it is saved."""

import hashlib
import logging
import time
from typing import Any, Dict, List, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app.schemas.code_metric import (
    TRY_UNITS,
    CodeError,
    CodeTryRequest,
    CodeTryResult,
    CodeTryRow,
)
from rhesis.backend.app.schemas.metric import PREVIEW_TRACES_DEFAULT
from rhesis.backend.app.services.code_metric.runner import UnitTooLarge, run_code
from rhesis.backend.app.services.telemetry.target_preview import (
    matching_units_of,
    recent_traces,
    unit_sample,
)
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics.providers.native.code_metric import CodeMetric
from rhesis.sdk.metrics.targets import ResultKey, Target, Unit, evaluate_unit
from rhesis.sdk.models.request_timeout import scoped_request_timeout

logger = logging.getLogger(__name__)

#: A person is waiting, so give up on the runner sooner than a test run does.
TRY_SECONDS = 20.0
#: The runner's ``error.type`` for a unit that ran out of time.
_TIMEOUT = "TimeoutError"

UnitOf = Tuple[Trace, Unit]


def example_trace() -> Trace:
    """What the code runs on in a project with nothing recorded yet."""
    return Trace.from_response(
        "Where is my order 4821?",
        "Your order 4821 shipped yesterday and arrives on Friday.",
        context=["Order 4821: shipped, expected delivery Friday."],
        tool_calls=[
            {"name": "get_order", "arguments": {"order_id": "4821"}, "output": {"state": "shipped"}}
        ],
        metadata={"language": "en"},
    )


def units_to_try(
    db: Session,
    organization_id: str,
    project_id: str,
    target: Target,
) -> Tuple[List[UnitOf], bool]:
    """Up to ``TRY_UNITS`` units from different traces first, and whether they come from the
    built-in example. ``db`` must be scoped to the project."""
    traces = recent_traces(db, project_id, PREVIEW_TRACES_DEFAULT, organization_id)
    found = [
        (place, (trace, unit))
        for trace in traces
        for place, unit in enumerate(matching_units_of(target, trace))
    ]
    if found:
        found.sort(key=lambda item: item[0])
        return [unit for _, unit in found[:TRY_UNITS]], False
    trace = example_trace()
    # A target the example has nothing for, such as a tool by name, gets the whole trace.
    units = target.select(trace) or Target.coerce("run").select(trace)
    return [(trace, units[0])], True


def run_on_example(code: str) -> CodeTryRow:
    """What ``code`` does on the built-in example. Raises ``CodeRunnerError``."""
    trace, target = example_trace(), Target.coerce("run")
    metric = CodeMetric(code=code, name="Example")
    return _row(metric, target, trace, target.select(trace)[0], example=True)


def try_code(
    db: Session, organization_id: str, user_id: str, project_id: str, body: CodeTryRequest
) -> CodeTryResult:
    """Run ``body.code`` on a few recent units. Raises ValueError for code that can't run or a
    target it can't take, and ``CodeRunnerError`` when the runner can't be used."""
    target = Target.coerce(body.target)
    CodeMetric.validate_config({"code": body.code})
    units, example = units_to_try(db, organization_id, project_id, target)

    metric = CodeMetric(code=body.code, name="Try it")
    deadline = time.monotonic() + TRY_SECONDS
    rows: List[CodeTryRow] = []
    with scoped_request_timeout(
        lambda: TRY_SECONDS, remaining_budget=lambda: deadline - time.monotonic()
    ):
        for trace, unit in units:
            rows.append(_row(metric, target, trace, unit, example))
            # Code too slow for one unit is too slow for the rest.
            timed_out = rows[-1].error and rows[-1].error.type == _TIMEOUT
            if timed_out or time.monotonic() >= deadline:
                break
    _log(organization_id, user_id, body.code, rows)
    return CodeTryResult(rows=rows, example=example)


def _row(metric: CodeMetric, target: Target, trace: Trace, unit: Unit, example: bool) -> CodeTryRow:
    ran: Dict[str, Any] = {}

    def run(code: str, data: Dict[str, Any]) -> Dict[str, Any]:
        ran.update(run_code(code, data))
        return ran

    metric.run_code = run
    on = target if unit.span is not None else Target.coerce("run")
    sample = unit_sample(trace, unit)
    try:
        result = evaluate_unit(metric, on, unit)
    except UnitTooLarge as e:
        return CodeTryRow(
            trace_id=None if example else sample.trace_id,
            input=sample.input,
            output=sample.output,
            error=CodeError(message=str(e)),
        )
    passed = result.details.get(ResultKey.IS_SUCCESSFUL)
    error = ran.get("error")
    if error is None and passed is None:
        error = {"message": result.details.get(ResultKey.ERROR)}
    return CodeTryRow(
        trace_id=None if example else sample.trace_id,
        input=sample.input,
        output=sample.output,
        is_successful=passed,
        reason=None if error else result.details.get(ResultKey.REASON),
        details=result.details.get(ResultKey.DETAILS),
        stdout=ran.get("stdout", ""),
        error=CodeError(**error) if error else None,
        duration_ms=ran.get("duration_ms"),
    )


def _log(organization_id: str, user_id: str, code: str, rows: List[CodeTryRow]) -> None:
    """Who tried which code, by its hash. Never the code or the data."""
    logger.info(
        "Metric code tried: organization=%s user=%s code=%s units=%d failed=%d",
        organization_id,
        user_id,
        hashlib.sha256(code.encode("utf-8", "replace")).hexdigest()[:16],
        len(rows),
        sum(1 for row in rows if row.error),
    )
