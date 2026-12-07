"""``get_trace_compact``: one trace as text sized for a model's context (contract 9.3).

Built on the judges' own renderer with marks, so ``[6]`` in a judge's reason is ``[6]``
here. Failing judged spans are marked, effect spans show their changes, and a results block
lists each metric's verdict.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from sqlalchemy import select
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import DevRunError, MetricResultLevel
from rhesis.backend.app.crud.metric_result import results_for_trace
from rhesis.backend.app.services.dev_run.failures import clip, test_labels
from rhesis.backend.app.services.dev_session.errors import DevSessionProblem
from rhesis.backend.app.services.telemetry.evaluation_trace import stored_evaluation_trace
from rhesis.sdk.entities.trace import Trace
from rhesis.sdk.metrics.trace_text import keep_root, numbered_spans, render_trace

DEFAULT_TOKENS = 4_000
MIN_TOKENS = 1_000
MAX_TOKENS = 12_000
#: Characters per token the budget assumes. A trace of span headers (ids, paths, numbers)
#: sent as JSON, where each newline and quote is escaped, measured 2.46 characters per o200k
#: token; prose runs near 4.
CHARS_PER_TOKEN = 2.3
REASON_CHARS = 300
MARK_CHARS = 120


def _problem(status: int, code: DevRunError, message: str, fix: str) -> DevSessionProblem:
    return DevSessionProblem(status, code, message, fix)


def _verdict(row: Any) -> str:
    if row.not_applicable:
        return "not applicable"
    if row.is_successful is None:
        return "inconclusive"
    return "pass" if row.is_successful else "fail"


def _marks(rows: List[Any]) -> Dict[str, List[str]]:
    """Notes per span id: each failing unit, and each span a failing judge cited."""
    marks: Dict[str, List[str]] = {}
    for row in rows:
        if row.is_successful is not False or row.not_applicable:
            continue
        if row.level == MetricResultLevel.UNIT.value and row.unit_span_id:
            reason = clip(row.reason, MARK_CHARS)
            note = f"fail {row.metric_name}" + (f": {reason}" if reason else "")
            marks.setdefault(row.unit_span_id, []).append(note)
        for cited in row.relevant_spans or []:
            span_id = cited.get("span_id") if isinstance(cited, dict) else None
            if span_id and f"fail {row.metric_name}" not in marks.get(span_id, []):
                marks.setdefault(span_id, []).append(f"fail {row.metric_name}")
    return marks


def _result_lines(rows: List[Any], numbers: Dict[str, int]) -> List[str]:
    """One line per metric: its combined verdict, score and reason, or a rule's values."""
    lines = []
    for row in rows:
        if row.level != MetricResultLevel.METRIC.value:
            continue
        parts = [row.metric_name, _verdict(row)]
        if row.score is not None:
            parts.append(f"{row.score:g}")
        failing_units = sorted(
            numbers[r.unit_span_id]
            for r in rows
            if r.metric_name == row.metric_name
            and r.level == MetricResultLevel.UNIT.value
            and r.is_successful is False
            and r.unit_span_id in numbers
        )
        cited = "".join(f"[{n}]" for n in failing_units)
        detail = f'"{clip(row.reason, REASON_CHARS)}"' if row.reason else ""
        if detail and row.is_successful is not True:
            parts.append(f"{detail} {cited}".strip())
        lines.append("  " + "  ".join(parts))
    return ["results:", *lines] if lines else []


def _header(db: Session, trace_id: str, rows: List[Any]) -> List[str]:
    """Which test, repeat and run the trace is, and its failing metrics."""
    span, result_table = models.Trace, models.TestResult
    result = db.execute(
        select(span.test_run_id, span.test_id, result_table.repeat_index)
        .join(result_table, result_table.id == span.test_result_id)
        .where(span.trace_id == trace_id)
        .limit(1)
    ).first()
    line = f"trace {trace_id}"
    if result is not None:
        test_run_id, test_id, repeat = result
        label = test_labels(db, [str(test_id)]).get(str(test_id)) if test_id else None
        line += f'  test "{label}"' if label else ""
        line += f"  repeat {repeat}  run {test_run_id}"
    failing = [
        r.metric_name
        for r in rows
        if r.level == MetricResultLevel.METRIC.value and r.is_successful is False
    ]
    verdict = f"verdict fail: {', '.join(failing)}" if failing else None
    return [line, verdict] if verdict else [line]


def _focused(trace: Trace, focus_span_id: Optional[str], turn: Optional[int]) -> Trace:
    """Only the turn holding ``focus_span_id``, or turn ``turn``, numbered as in the whole."""
    if turn is not None:
        roots = trace._turn_roots()
        if not 1 <= turn <= len(roots):
            raise _problem(
                422,
                DevRunError.INVALID_REQUEST,
                f"The trace has {len(roots)} turns; turn {turn} is not one of them.",
                f"Pass a turn from 1 to {len(roots)}, or leave it out.",
            )
        return keep_root(trace, roots[turn - 1].span_id)
    if focus_span_id is None:
        return trace
    root_of: Dict[str, Optional[str]] = {}
    current_root: Optional[str] = None
    for numbered in numbered_spans(trace):
        if numbered.is_root:
            current_root = numbered.span.span_id
        root_of[numbered.span.span_id] = current_root
    if focus_span_id not in root_of:
        raise _problem(
            404,
            DevRunError.TRACE_NOT_FOUND,
            f"Span {focus_span_id} is not in trace {trace.trace_id}.",
            "Pass a span_id from a failure group's sample of this trace.",
        )
    return keep_root(trace, root_of[focus_span_id])


def _span_id_line(numbers: Dict[str, int], marked: List[str]) -> Optional[str]:
    shown = sorted((numbers[s], s) for s in marked if s in numbers)
    if not shown:
        return None
    return "span ids: " + " ".join(f"[{n}] {s}" for n, s in shown)


def compact_trace(
    db: Session,
    trace_id: str,
    organization_id: str,
    project_id: str,
    focus_span_id: Optional[str] = None,
    turn: Optional[int] = None,
    max_tokens: int = DEFAULT_TOKENS,
) -> Dict[str, Any]:
    trace = stored_evaluation_trace(db, trace_id, organization_id, project_id)
    if trace is None:
        raise _problem(
            404,
            DevRunError.TRACE_NOT_FOUND,
            f"No trace {trace_id} in this project.",
            "Pass a trace_id from get_run_summary or list_failure_groups, with its project_id.",
        )
    rows = results_for_trace(db, project_id, trace_id)
    marks = _marks(rows)
    head = _header(db, trace_id, rows)
    trace = _focused(trace, focus_span_id, turn)
    numbers = {n.span.span_id: n.index for n in numbered_spans(trace)}
    tail = _result_lines(rows, numbers)
    span_line = _span_id_line(numbers, list(marks))
    extra = head + tail + ([span_line] if span_line else [])
    budget = int(max_tokens * CHARS_PER_TOKEN) - sum(len(line) + 1 for line in extra)
    rendered = render_trace(trace, max_chars=max(budget, 0), marks=marks)
    text = "\n".join([*head, rendered.text, *tail, *([span_line] if span_line else [])])
    return {
        "trace_id": trace_id,
        "project_id": str(project_id),
        "text": text,
        "left_out": rendered.left_out,
        "cut": rendered.cut,
        "span_ids": {str(numbers[s]): s for s in marks if s in numbers},
    }
