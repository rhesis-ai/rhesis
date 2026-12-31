"""A run's failures grouped by cause (contract 9.2), for ``list_failure_groups`` and the run
summary.

A group is the failing results that share a metric, what was judged (a tool, a probe, the
conversation), the agent, the judged span's error class and, for rules, the expected value.
Its key hashes those, so the same cause has the same key in every run.
"""

from __future__ import annotations

import hashlib
import json
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

from sqlalchemy import and_, false, func, select
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import (
    DevRunError,
    FailureKind,
    MetricEntryKey,
    MetricResultLevel,
)
from rhesis.backend.app.crud.test_run import get_unjudged_metrics_for_run
from rhesis.backend.app.outcomes import Execution
from rhesis.backend.app.services.dev_run.holdout import held_out_tests
from rhesis.backend.app.services.dev_work.errors import DevWorkProblem
from rhesis.backend.app.services.test_run import TERMINAL_RUN_STATUSES
from rhesis.backend.jobs.enums import RunStatus
from rhesis.sdk.metrics.targets import TargetKind
from rhesis.telemetry.attributes import AIAttributes, CodeAttributes, code_location

#: Most groups per page, and samples per group in a page or in the summary.
PAGE_SIZE = 10
LIST_SAMPLES = 3
ONE_GROUP_SAMPLES = 10
WHAT_CHARS = 160
REASON_CHARS = 300
REPLY_CHARS = 300
TEST_LABEL_CHARS = 80
KEY_CHARS = 8
_EXCEPTION_EVENT = "exception"
_EXCEPTION_TYPE = "exception.type"
_CODE_KEYS = (
    CodeAttributes.FUNCTION_NAME,
    CodeAttributes.FILE_PATH,
    CodeAttributes.LINE_NUMBER,
    CodeAttributes.OLD_FUNCTION_NAME,
    CodeAttributes.OLD_FILE_PATH,
    CodeAttributes.OLD_LINE_NUMBER,
)


@dataclass
class Failure:
    """One failing metric result, or one test that errored."""

    kind: FailureKind
    test_id: str
    repeat: int
    test_result_id: str
    metric_id: Optional[str] = None
    metric: Optional[str] = None
    target: Optional[str] = None
    span_name: Optional[str] = None
    agent: Optional[str] = None
    measured: Any = None
    expected: Any = None
    reason: Optional[str] = None
    trace_id: Optional[str] = None
    span_id: Optional[str] = None
    error: Optional[str] = None
    change: Optional[str] = None
    where: Optional[str] = None
    reply: Optional[str] = None

    @property
    def on(self) -> Optional[str]:
        if self.kind == FailureKind.EXECUTION_ERROR:
            return None
        return " ".join(p for p in (self.target, self.span_name) if p) or None

    @property
    def is_rule(self) -> bool:
        return self.measured is not None or self.expected is not None

    def key(self) -> str:
        parts = [
            self.kind.value,
            self.metric_id or self.metric,
            self.on,
            self.agent,
            self.error,
            json.dumps(self.expected, sort_keys=True, default=str) if self.is_rule else None,
        ]
        digest = hashlib.sha256(json.dumps(parts, default=str).encode()).hexdigest()
        return digest[:KEY_CHARS]


@dataclass
class Group:
    key: str
    failures: List[Failure] = field(default_factory=list)


def prune(value: Dict[str, Any], *, empty: bool = False) -> Dict[str, Any]:
    """Leave out null fields, and with ``empty`` empty lists too, to keep answers small."""
    return {k: v for k, v in value.items() if v is not None and not (empty and v == [])}


def clip(text: Optional[str], limit: int) -> Optional[str]:
    """``text`` on one line, at most ``limit`` characters; None when empty."""
    if not text:
        return None
    text = " ".join(str(text).split())
    return text if len(text) <= limit else text[: limit - 1] + "…"


def _what(failure: Failure, limit: int) -> Optional[str]:
    """An effect's change, else the reason: a rule's names the measured and expected values
    with the operator, which the stored ``expected`` lacks."""
    return clip(failure.change or failure.reason, limit)


# --- Reading the run ---------------------------------------------------------------------


def _metric_failures(db: Session, test_run_id: Any) -> List[Failure]:
    """The metric results that failed, and those that errored: their rows have no verdict."""
    unjudged = get_unjudged_metrics_for_run(db, test_run_id)
    table, result = models.MetricResult, models.TestResult
    rows = db.execute(
        select(table, result.test_id, result.repeat_index)
        .join(result, and_(result.id == table.test_result_id, result.deleted_at.is_(None)))
        .where(
            table.test_run_id == test_run_id,
            table.deleted_at.is_(None),
            table.is_successful.isnot(True),
            table.not_applicable == false(),
        )
        .order_by(table.occurred_at, table.unit_index)
    ).all()
    rows = [
        (row, *rest)
        for row, *rest in rows
        if row.is_successful is False
        or unjudged.get((str(row.test_result_id), row.metric_name)) == MetricEntryKey.ERROR
    ]
    # A per-span metric's combined row repeats what its failing units say.
    with_units = {
        (row.test_result_id, row.metric_name)
        for row, *_ in rows
        if row.level == MetricResultLevel.UNIT.value
    }
    return [
        Failure(
            kind=FailureKind.METRIC,
            test_id=str(test_id),
            repeat=repeat,
            test_result_id=str(row.test_result_id),
            metric_id=str(row.metric_id) if row.metric_id else None,
            metric=row.metric_name,
            target=row.target,
            span_name=row.span_name if row.level == MetricResultLevel.UNIT.value else None,
            agent=row.agent_name,
            measured=row.measured,
            expected=row.expected,
            reason=row.reason,
            trace_id=row.trace_id,
            span_id=row.unit_span_id,
        )
        for row, test_id, repeat in rows
        if row.level == MetricResultLevel.UNIT.value
        or (row.test_result_id, row.metric_name) not in with_units
    ]


def _output_error(output: Any) -> Tuple[Optional[str], Optional[str]]:
    if not isinstance(output, dict):
        return None, None
    error = output.get("error")
    # An invoker's error says only ``True`` here, and why in the message.
    message = error if error and error is not True else output.get("message")
    if not message:
        return _conversation_error(output)
    return output.get("error_type"), str(message)


def _conversation_error(output: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    """A multi-turn test keeps the agent's error inside the conversation: the last message
    Penelope sent that came back with ``success: false``."""
    for turn in reversed(output.get("history") or []):
        for execution in reversed((turn or {}).get("executions") or []):
            content = ((execution or {}).get("tool_message") or {}).get("content")
            try:
                answer = json.loads(content) if isinstance(content, str) else content
            except ValueError:
                continue
            if isinstance(answer, dict) and answer.get("success") is False and answer.get("error"):
                details = (answer.get("metadata") or {}).get("error_details") or {}
                return details.get("error_type"), str(answer["error"])
    return None, None


def _error_failures(db: Session, test_run_id: Any) -> List[Failure]:
    result = models.TestResult
    rows = db.execute(
        select(result.id, result.test_id, result.repeat_index, result.test_output)
        .where(
            result.test_run_id == test_run_id,
            result.deleted_at.is_(None),
            result.execution == Execution.ERROR.value,
        )
        .order_by(result.created_at)
    ).all()
    failures = []
    for result_id, test_id, repeat, output in rows:
        error, message = _output_error(output)
        failures.append(
            Failure(
                kind=FailureKind.EXECUTION_ERROR,
                test_id=str(test_id),
                repeat=repeat,
                test_result_id=str(result_id),
                error=error,
                reason=message,
            )
        )
    return failures


def first_roots(db: Session, result_ids: Iterable[Any]) -> Dict[str, Tuple[str, str]]:
    """The trace and span id of each result's first root span."""
    span = models.Trace
    rows = db.execute(
        select(span.test_result_id, span.trace_id, span.span_id)
        .where(span.test_result_id.in_(result_ids), span.parent_span_id.is_(None))
        .order_by(span.test_result_id, span.start_time)
        .distinct(span.test_result_id)
    ).all()
    return {str(result_id): (trace_id, span_id) for result_id, trace_id, span_id in rows}


def _first_trace_of_results(db: Session, failures: Sequence[Failure]) -> None:
    """An errored test has no judged span; its sample points at its trace's first root."""
    missing = {f.test_result_id for f in failures if f.trace_id is None}
    if not missing:
        return
    found = first_roots(db, missing)
    for failure in failures:
        if failure.trace_id is None and failure.test_result_id in found:
            failure.trace_id, failure.span_id = found[failure.test_result_id]


@dataclass
class _SpanFacts:
    parent: Optional[str]
    error: Optional[str]
    location: Optional[str]
    change: Optional[str]


def _event_error(events: Any) -> Optional[str]:
    for event in events or []:
        if isinstance(event, dict) and event.get("name") == _EXCEPTION_EVENT:
            error = (event.get("attributes") or {}).get(_EXCEPTION_TYPE)
            if error:
                return str(error)
    return None


def _change_text(key: Optional[str], before: Optional[str], after: Optional[str]) -> Optional[str]:
    if not key:
        return None
    none = "(none)"
    return f"{key}: {none if before is None else before} -> {none if after is None else after}"


def _span_facts(db: Session, trace_ids: Iterable[str]) -> Dict[Tuple[str, str], _SpanFacts]:
    """Parent, error class, code location and effect change of every span in the traces,
    read without the spans' large attributes."""
    trace_ids = sorted({t for t in trace_ids if t})
    if not trace_ids:
        return {}
    span = models.Trace
    attribute = span.attributes
    code = func.jsonb_strip_nulls(
        func.jsonb_build_object(*[part for key in _CODE_KEYS for part in (key, attribute[key])])
    )
    rows = db.execute(
        select(
            span.trace_id,
            span.span_id,
            span.parent_span_id,
            span.events,
            attribute[AIAttributes.ERROR_TYPE].astext,
            code,
            attribute[AIAttributes.EFFECT_KEY].astext,
            attribute[AIAttributes.EFFECT_BEFORE].astext,
            attribute[AIAttributes.EFFECT_AFTER].astext,
        ).where(span.trace_id.in_(trace_ids), span.deleted_at.is_(None))
    ).all()
    return {
        (trace_id, span_id): _SpanFacts(
            parent=parent,
            error=error_type or _event_error(events),
            location=code_location(code or {}),
            change=_change_text(key, before, after),
        )
        for trace_id, span_id, parent, events, error_type, code, key, before, after in rows
    }


def _located(
    facts: Dict[Tuple[str, str], _SpanFacts], trace_id: str, span_id: str
) -> Optional[str]:
    """The span's code location, else its nearest ancestor's."""
    seen = set()
    while span_id and span_id not in seen:
        seen.add(span_id)
        fact = facts.get((trace_id, span_id))
        if fact is None:
            return None
        if fact.location:
            return fact.location
        span_id = fact.parent
    return None


def _add_span_facts(db: Session, failures: Sequence[Failure]) -> None:
    facts = _span_facts(db, (f.trace_id for f in failures))
    for failure in failures:
        if not (failure.trace_id and failure.span_id):
            continue
        fact = facts.get((failure.trace_id, failure.span_id))
        if fact is None:
            continue
        if failure.kind == FailureKind.METRIC:
            failure.error = fact.error
            if failure.target == TargetKind.EFFECT.value:
                failure.change = fact.change
        failure.where = _located(facts, failure.trace_id, failure.span_id)


def run_failures(db: Session, test_run: Any) -> List[Failure]:
    """The run's failures, without those of held-out tests."""
    held_out = held_out_tests(db, [test_run])
    failures = [
        failure
        for failure in _metric_failures(db, test_run.id) + _error_failures(db, test_run.id)
        if failure.test_id not in held_out
    ]
    _first_trace_of_results(db, failures)
    _add_span_facts(db, failures)
    return failures


def group_failures(failures: Iterable[Failure]) -> List[Group]:
    """Groups by key, the most failing first; ties by key, so the order is stable."""
    groups: Dict[str, Group] = {}
    for failure in failures:
        key = failure.key()
        groups.setdefault(key, Group(key)).failures.append(failure)
    return sorted(groups.values(), key=lambda g: (-len(g.failures), g.key))


# --- Shaping for Claude ------------------------------------------------------------------


def test_labels(db: Session, test_ids: Iterable[str]) -> Dict[str, str]:
    """Each test's prompt, or a multi-turn test's goal, on one line."""
    ids = sorted(set(test_ids))
    if not ids:
        return {}
    test, prompt = models.Test, models.Prompt
    rows = db.execute(
        select(test.id, prompt.content, test.test_configuration)
        .outerjoin(prompt, prompt.id == test.prompt_id)
        .where(test.id.in_(ids))
    ).all()
    labels = {}
    for test_id, content, configuration in rows:
        goal = (configuration or {}).get("goal") if isinstance(configuration, dict) else None
        labels[str(test_id)] = clip(content or goal, TEST_LABEL_CHARS) or str(test_id)
    return labels


def _samples(group: Group, limit: int, skip: int = 0) -> List[Failure]:
    """Up to ``limit`` failures after ``skip``, one per test first, then the rest in order."""
    first, rest, seen = [], [], set()
    for failure in group.failures:
        (rest if failure.test_id in seen else first).append(failure)
        seen.add(failure.test_id)
    return (first + rest)[skip : skip + limit]


def _sample(
    failure: Failure, labels: Optional[Dict[str, str]], with_reason: bool
) -> Dict[str, Any]:
    sample = {
        "test": labels.get(failure.test_id, failure.test_id) if labels is not None else None,
        "repeat": failure.repeat,
        "trace_id": failure.trace_id,
        "span_id": failure.span_id,
    }
    if with_reason:
        sample["reason"] = clip(failure.reason, REASON_CHARS)
        sample["reply"] = clip(failure.reply, REPLY_CHARS)
    return prune(sample)


def group_view(
    group: Group,
    labels: Optional[Dict[str, str]],
    samples: int,
    with_reason: bool = False,
    what_chars: int = WHAT_CHARS,
    skip: int = 0,
) -> Dict[str, Any]:
    """A group as the tools show it; samples name their test when ``labels`` are given."""
    first = group.failures[0]
    wheres = Counter(f.where for f in group.failures if f.where)
    view = {
        "key": group.key,
        "count": len(group.failures),
        "tests": len({f.test_id for f in group.failures}),
        "metric": first.metric if first.kind == FailureKind.METRIC else None,
        "kind": first.kind.value if first.kind != FailureKind.METRIC else None,
        "on": first.on,
        "error": first.error,
        "what": _what(first, what_chars),
        "where": wheres.most_common(1)[0][0] if wheres else None,
    }
    picked = _samples(group, samples, skip)
    shaped = [_sample(f, labels, with_reason) for f in picked]
    if samples == 1:
        view["sample"] = shaped[0] if shaped else None
    else:
        view["samples"] = shaped
    return prune(view)


def failure_groups(db: Session, test_run: Any) -> List[Group]:
    return group_failures(run_failures(db, test_run))


def reply_of(output: Any) -> Optional[str]:
    """The agent's reply in a stored test output; for a conversation, the last one."""
    if not isinstance(output, dict):
        return None
    if turns := output.get("conversation_summary"):
        return (turns[-1] or {}).get("target_response")
    reply = output.get("output")
    return str(reply) if reply else None


def _add_replies(db: Session, failures: Sequence[Failure]) -> None:
    result = models.TestResult
    ids = {f.test_result_id for f in failures}
    rows = db.execute(select(result.id, result.test_output).where(result.id.in_(ids))).all()
    replies = {str(result_id): reply_of(output) for result_id, output in rows}
    for failure in failures:
        failure.reply = replies.get(failure.test_result_id)


def labels_for(db: Session, groups: Sequence[Group], samples: int, skip: int = 0) -> Dict[str, str]:
    return test_labels(db, (f.test_id for g in groups for f in _samples(g, samples, skip)))


def run_status(test_run: Any) -> str:
    attributes = test_run.attributes or {}
    if attributes.get("status"):
        return attributes["status"]
    return test_run.status.name if test_run.status else RunStatus.QUEUED.value


def require_ended(db: Session, test_run: Any, what: str) -> None:
    """Refuse to list ``what`` of a run that is still going: an empty answer reads as "none"."""
    status = run_status(test_run)
    if status in TERMINAL_RUN_STATUSES:
        return
    result = models.TestResult
    done = db.scalar(
        select(func.count()).where(result.test_run_id == test_run.id, result.deleted_at.is_(None))
    )
    total = (test_run.attributes or {}).get("total_tests")
    progress = f", {done} of {total} done" if total else ""
    raise DevWorkProblem(
        409,
        DevRunError.RUN_NOT_FINISHED,
        f"Run {test_run.id} is still going ({status.lower()}{progress}), so its {what} "
        "aren't all known yet.",
        "Look at its summary until the run has ended, then ask again.",
    )


def run_failure_groups(
    db: Session, test_run: Any, key: Optional[str] = None, skip: int = 0, limit: int = PAGE_SIZE
) -> Any:
    """A page of groups with 3 samples each, or with ``key`` one group with 10, each with
    the reason and the reply.
    ``skip`` counts groups, or with ``key`` that group's samples. Refused while the run is
    still going."""
    require_ended(db, test_run, "failures")
    groups = failure_groups(db, test_run)
    if key is None:
        page = groups[skip : skip + limit]
        labels = labels_for(db, page, LIST_SAMPLES)
        return [group_view(g, labels, samples=LIST_SAMPLES) for g in page]
    group = next((g for g in groups if g.key == key), None)
    if group is None:
        raise DevWorkProblem(
            404,
            DevRunError.GROUP_NOT_FOUND,
            f"Run {test_run.id} has no failure group {key}.",
            "Call list_failure_groups without key to see this run's groups; a cause that is "
            "gone has no group.",
        )
    labels = labels_for(db, [group], ONE_GROUP_SAMPLES, skip)
    _add_replies(db, _samples(group, ONE_GROUP_SAMPLES, skip))
    return group_view(group, labels, samples=ONE_GROUP_SAMPLES, with_reason=True, skip=skip)
