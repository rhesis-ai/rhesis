"""Store every test output in one shape

``test_result.test_output`` held whatever the run that wrote it produced: an endpoint's raw
response, an invoker error, a scripted conversation's summary, Penelope's whole result, or an
engine error. Each result now stores ``rhesis.sdk.spec.TestOutput``: its turns in order, why
the run stopped, and the error that voids it, if any. This rewrites every old row into it.

The conversion is a frozen copy in this file, on plain dicts, so later model changes can't
break it. A row it can't place becomes one reply, so nothing fails. A row already in the new
shape is skipped, so a rerun only does what's left. SQL NULL, JSON null and ``{}`` become
NULL: nothing was recorded. An output with no trace id takes the trace of its first linked
span. Penelope's goal criteria move onto the result's Goal Achievement metric row when that
row has none, since ``goal_evaluation`` is gone. Turn verdicts in the old summaries are
dropped: each came from a turn annotation, which is still stored and is now the record.

Each page of results commits on its own (``autocommit_block()``), with the tenant scope bound
for the session, as in ``1924e6ab1c6f``.

Test result embeddings stay: the embedding graph rebuilds only test and chunk embeddings, so
a dropped one would not come back. Saving a result refreshes its own.

Downgrade can't bring the old fields back. Back up before upgrading.

Revision ID: 21092829fe9f
Revises: dcbf595044b7
Create Date: 2026-12-17
"""

import json
import logging
from collections import Counter
from contextlib import contextmanager
from typing import Any, Dict, Iterator, List, Optional, Sequence, Tuple, Union

import sqlalchemy as sa
from alembic import op

from rhesis.backend.alembic.utils.tenant_scope import iter_tenant_scopes

revision: str = "21092829fe9f"
down_revision: Union[str, None] = "dcbf595044b7"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

logger = logging.getLogger("alembic.runtime.migration")

_PAGE_SIZE = 200
_LOCK_TIMEOUT = "120s"

SCRIPT, GIVEN, SIMULATED = "script", "given", "simulated"
SCRIPT_ENDED, ERROR = "script_ended", "error"
NOT_RUN, ENDPOINT, SIMULATION, RUN, JUDGING = "not_run", "endpoint", "simulation", "run", "judging"

PENELOPE_STOPS = {
    "success": "goal_achieved",
    "failure": "goal_failed",
    "max_turns": "max_turns",
    "timeout": "timeout",
    "error": ERROR,
}
STOP_FINDING_PREFIXES = ("Workflow validation blocked execution:", "Error:")
PENELOPE_STOPPED_EARLY = "Penelope could not finish the conversation."
JUDGING_PREFIX = "Judging it again failed"
NO_OUTPUT = "No output was recorded"

SUMMARY = "conversation_summary"
# A processed response's keys that aren't the endpoint's own fields.
_RESPONSE_KEYS = frozenset(
    {
        "output",
        "response",
        "context",
        "metadata",
        "tool_calls",
        "output_files",
        "trace_id",
        "version_info",
        "conversation_id",
        "_deferred_trace",
    }
)
_FAILURE_DETAILS = ("request", "response_headers", "uri", "duration_ms", "context")
_PENELOPE_KEYS = ("history", "goal_evaluation", "findings", "goal_achieved", "turns_used")


# --- Reading old values ---------------------------------------------------------------------


def _text(value: Any) -> Optional[str]:
    if value is None:
        return None
    return value if isinstance(value, str) else json.dumps(value)


def _context(value: Any) -> Optional[List[Any]]:
    if value is None or value == "" or value == []:
        return None
    return value if isinstance(value, list) else [value]


def _metadata(value: Any) -> Optional[Dict[str, Any]]:
    if value is None or value == {}:
        return None
    return value if isinstance(value, dict) else {"value": value}


def _tool_calls(value: Any) -> Optional[List[Dict[str, Any]]]:
    if not value:
        return None
    items = value if isinstance(value, list) else [value]
    return [item if isinstance(item, dict) else {"value": item} for item in items]


def _status_code(value: Any) -> Optional[int]:
    if isinstance(value, int) and not isinstance(value, bool):
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def is_failure(data: Dict[str, Any]) -> bool:
    """Frozen copy of ``response_extractor.is_endpoint_failure``."""
    if data.get("error_type") == "http_error":
        return True
    status = _status_code(data.get("status_code"))
    if data.get("error") and status is not None and status >= 400:
        return True
    return bool(data.get("error")) and bool(data.get("error_type"))


def failure(data: Dict[str, Any]) -> Dict[str, Any]:
    """An invoker error dict as a turn's ``EndpointFailure``."""
    message = data.get("output") or data.get("message") or data.get("error")
    content = data.get("response_content") or data.get("response_body")
    details = {key: data[key] for key in _FAILURE_DETAILS if data.get(key) is not None}
    found = {
        "message": message if isinstance(message, str) else "Endpoint invocation failed",
        "error_type": data.get("error_type"),
        "status_code": _status_code(data.get("status_code")),
        "reason": data.get("reason"),
        "response_content": _text(content),
        "details": details or None,
    }
    return {key: value for key, value in found.items() if value is not None}


def failure_summary(data: Dict[str, Any]) -> str:
    """Frozen copy of ``summarize_endpoint_failure``'s summary line."""
    status = _status_code(data.get("status_code"))
    output = str(data.get("output") or "").strip()
    detail = str(data.get("message") or "").strip()
    message = output or detail
    if output and detail and detail not in output:
        message = f"{output}: {detail}"
    label = f"HTTP {status}" if status is not None else "an error"
    if message and (status is None or str(status) not in message):
        return f"Endpoint returned {label}: {message}"
    return message or f"Endpoint returned {label}"


def _sent_inputs(spec_turns: List[Any]) -> List[str]:
    return [
        str(turn.get("input") or "")
        for turn in spec_turns
        if isinstance(turn, dict) and turn.get("reply") is None
    ]


def _source(position: int, spec_turns: List[Any]) -> str:
    if position >= len(spec_turns):
        return SIMULATED
    turn = spec_turns[position]
    return GIVEN if isinstance(turn, dict) and turn.get("reply") is not None else SCRIPT


# --- Building new values --------------------------------------------------------------------


def _turn(index: int, source: str, text: Any, **fields: Any) -> Dict[str, Any]:
    turn = {"index": index, "source": source, "input": str(text or ""), "files": []}
    turn.update({key: value for key, value in fields.items() if value not in (None, [], {})})
    return turn


def _output(turns: List[Dict[str, Any]], stop_reason: str, **fields: Any) -> Dict[str, Any]:
    output = {"turns": turns, "stop_reason": stop_reason}
    output.update({key: value for key, value in fields.items() if value is not None})
    return output


def _run_error(kind: str, message: str, **fields: Any) -> Dict[str, Any]:
    error = {"kind": kind, "message": message or "The run failed"}
    error.update({key: value for key, value in fields.items() if value is not None})
    return error


def _response_turn(data: Dict[str, Any], text: str) -> Dict[str, Any]:
    reply = data.get("output") if data.get("output") is not None else data.get("response")
    extra = {k: v for k, v in data.items() if k not in _RESPONSE_KEYS and v is not None}
    return _turn(
        0,
        SCRIPT,
        text,
        reply=_text(reply),
        context=_context(data.get("context")),
        metadata=_metadata(data.get("metadata")),
        tool_calls=_tool_calls(data.get("tool_calls")),
        fields=extra or None,
    )


def _top(data: Dict[str, Any]) -> Dict[str, Any]:
    version = data.get("version_info")
    conversation = data.get("conversation_id")
    return {
        "trace_id": data.get("trace_id") if isinstance(data.get("trace_id"), str) else None,
        "conversation_id": conversation if isinstance(conversation, str) else None,
        "version_info": version if isinstance(version, dict) else None,
    }


# --- One shape each -------------------------------------------------------------------------


def _reply(data: Dict[str, Any], spec_turns: List[Any]) -> Dict[str, Any]:
    text = next(iter(_sent_inputs(spec_turns)), "")
    judging = data.get("error") if _is_judging(data.get("error")) else None
    if judging:
        data = {k: v for k, v in data.items() if k not in ("error", "status")}
    output = _output([_response_turn(data, text)], SCRIPT_ENDED, **_top(data))
    if judging:
        # A re-score couldn't judge it; the run itself ended as written.
        output["error"] = _run_error(JUDGING, judging)
    return output


def _failed_reply(data: Dict[str, Any], spec_turns: List[Any]) -> Dict[str, Any]:
    text = next(iter(_sent_inputs(spec_turns)), "")
    turn = _turn(0, SCRIPT, text, error=failure(data))
    error = _run_error(ENDPOINT, failure_summary(data), turn_index=0)
    return _output([turn], ERROR, error=error, **_top(data))


def _engine_error(data: Dict[str, Any]) -> Dict[str, Any]:
    message = str(data.get("output") or data.get("message") or "Execution failed")
    if not data.get("error_type"):
        return _output([], ERROR, error=_run_error(RUN, message))
    found = failure(data)
    found["message"] = message
    return _output([], ERROR, error=_run_error(ENDPOINT, message, failure=found))


def _is_judging(error: Any) -> bool:
    return isinstance(error, str) and error.startswith(JUDGING_PREFIX)


def _summary_turn(position: int, entry: Any, spec_turns: List[Any]) -> Dict[str, Any]:
    entry = entry if isinstance(entry, dict) else {}
    source = _source(position, spec_turns)
    reply = _text(entry.get("target_response"))
    error = None
    if entry.get("success") is False and reply and reply.startswith("Error:"):
        reply, error = None, {"message": entry.get("target_response")}
    reasoning = entry.get("penelope_reasoning") if source == SIMULATED else None
    files = [
        {"filename": str(f.get("filename") or "file"), "content_type": f.get("content_type")}
        for f in entry.get("sent_files") or []
        if isinstance(f, dict)
    ]
    turn = _turn(
        position,
        source,
        entry.get("penelope_message"),
        reply=reply,
        context=_context(entry.get("context")),
        metadata=_metadata(entry.get("metadata")),
        tool_calls=_tool_calls(entry.get("tool_calls")),
        reasoning=reasoning or None,
        error=error,
    )
    turn["files"] = [{k: v for k, v in f.items() if v is not None} for f in files]
    return turn


def _first_target_failure(history: Any) -> Optional[Dict[str, Any]]:
    """The invoker failure of Penelope's first ``send_message_to_target``, if it failed."""
    for step in history if isinstance(history, list) else []:
        interaction = step.get("target_interaction") if isinstance(step, dict) else None
        if not isinstance(interaction, dict):
            continue
        if interaction.get("tool_name") != "send_message_to_target":
            continue
        message = interaction.get("tool_message")
        content = message.get("content") if isinstance(message, dict) else None
        try:
            parsed = json.loads(content) if isinstance(content, str) else content
        except ValueError:
            return None
        metadata = parsed.get("metadata") if isinstance(parsed, dict) else None
        details = metadata.get("error_details") if isinstance(metadata, dict) else None
        return details if isinstance(details, dict) and is_failure(details) else None
    return None


def _penelope_error(data: Dict[str, Any], turns: List[Dict[str, Any]], first: int):
    """The error of a Penelope run: her first turn's failed call, or her stopping early."""
    failed = _first_target_failure(data.get("history"))
    if failed is not None:
        first = min(first, len(turns))
        if first == len(turns):
            turns.append(_turn(first, SIMULATED, ""))
        turns[first].pop("reply", None)
        turns[first]["error"] = failure(failed)
        return _run_error(ENDPOINT, failure_summary(failed), turn_index=first)
    if data.get("status") == "error":
        findings = [f for f in data.get("findings") or [] if isinstance(f, str)]
        reason = next((f for f in findings if f.startswith(STOP_FINDING_PREFIXES)), None)
        return _run_error(SIMULATION, reason or PENELOPE_STOPPED_EARLY)
    return None


def _simulation(data: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    if not any(key in data for key in _PENELOPE_KEYS):
        return None
    findings = [f for f in data.get("findings") or [] if isinstance(f, str)]
    model = data.get("model_info") if isinstance(data.get("model_info"), dict) else None
    return {"findings": findings, **({"model": model} if model else {})}


def _conversation_error(data, turns, spec_turns, simulation):
    """How the conversation ended and the error that voids it, as (stop_reason, error)."""
    status, error = data.get("status"), data.get("error")
    if _is_judging(error):
        # The re-score overwrote the status, so how the run ended is lost.
        return ERROR, _run_error(JUDGING, error)
    if is_failure(data):
        index = len(turns)
        sent = spec_turns[index] if index < len(spec_turns) else {}
        text = sent.get("input") if isinstance(sent, dict) else ""
        turns.append(_turn(index, SCRIPT, text, error=failure(data)))
        return ERROR, _run_error(ENDPOINT, failure_summary(data), turn_index=index)
    stop = PENELOPE_STOPS.get(status, SCRIPT_ENDED) if simulation else SCRIPT_ENDED
    found = _penelope_error(data, turns, len(spec_turns)) if simulation else None
    if found is not None:
        return ERROR, found
    if isinstance(error, str) and error:
        # A re-score discarded its metrics: the contract was stale or ambiguous.
        return stop, _run_error(JUDGING, error)
    return stop, None


def _conversation(data: Dict[str, Any], spec_turns: List[Any]) -> Dict[str, Any]:
    turns = [_summary_turn(i, entry, spec_turns) for i, entry in enumerate(data[SUMMARY])]
    simulation = _simulation(data)
    if simulation is None and data.get("status") in PENELOPE_STOPS:
        simulation = {"findings": []}
    stop, error = _conversation_error(data, turns, spec_turns, simulation)
    top = _top(data)
    if top["conversation_id"] is None:
        ids = [e.get("conversation_id") for e in data[SUMMARY] if isinstance(e, dict)]
        top["conversation_id"] = next((i for i in ids if isinstance(i, str) and i), None)
    return _output(turns, stop, error=error, simulation=simulation, **top)


def convert(old: Any, spec_turns: List[Any]) -> Tuple[Optional[Dict[str, Any]], str]:
    """An old ``test_output`` in the new shape, and the name of the shape it was."""
    if old is None or old == {}:
        return None, "empty"
    if not isinstance(old, dict):
        text = next(iter(_sent_inputs(spec_turns)), "")
        return _output([_turn(0, SCRIPT, text, reply=_text(old))], SCRIPT_ENDED), "text"
    if isinstance(old.get("turns"), list) and "stop_reason" in old:
        return old, "converted"
    if isinstance(old.get(SUMMARY), list):
        return _conversation(old, spec_turns), "conversation"
    if old.get("status") == "error" and old.get("error") is True:
        return _engine_error(old), "engine_error"
    if is_failure(old):
        return _failed_reply(old, spec_turns), "endpoint_failure"
    if set(old) <= {"status", "error"} and isinstance(old.get("error"), str):
        return _output([], ERROR, error=_run_error(NOT_RUN, old["error"])), "refused"
    return _reply(old, spec_turns), "reply"


# --- Walking the table ----------------------------------------------------------------------

_PAGE = sa.text("""
    SELECT CAST(id AS text) AS id, test_output, test_spec FROM test_result
    WHERE organization_id = CAST(:org_id AS uuid)
      AND project_id IS NOT DISTINCT FROM CAST(:project_id AS uuid)
      AND id > CAST(:after AS uuid)
      AND test_output IS NOT NULL
      AND NOT (
          jsonb_typeof(test_output) = 'object'
          AND test_output ? 'stop_reason'
          AND jsonb_typeof(test_output -> 'turns') = 'array'
      )
    ORDER BY id
    LIMIT :limit
""")

_FIRST_TRACES = sa.text("""
    SELECT DISTINCT ON (test_result_id) CAST(test_result_id AS text), trace_id FROM trace
    WHERE test_result_id = ANY(CAST(:ids AS uuid[]))
    ORDER BY test_result_id, start_time
""")

_WRITE = sa.text("""
    UPDATE test_result SET test_output = CAST(:output AS jsonb) WHERE id = CAST(:id AS uuid)
""")

_GOAL_CRITERIA = sa.text("""
    UPDATE metric_result
    SET details = COALESCE(details, CAST('{}' AS jsonb))
        || jsonb_build_object('criteria_evaluations', CAST(:criteria AS jsonb))
    WHERE test_result_id = CAST(:id AS uuid)
      AND level = 'metric'
      AND deleted_at IS NULL
      AND (
          metric_name = 'Goal Achievement'
          OR metric_id IN (SELECT id FROM metric WHERE class_name = 'GoalAchievementJudge')
      )
      AND NOT (COALESCE(details, CAST('{}' AS jsonb)) ? 'criteria_evaluations')
""")

_ZERO_ID = "00000000-0000-0000-0000-000000000000"


def _spec_turns(spec: Any) -> List[Any]:
    turns = spec.get("turns") if isinstance(spec, dict) else None
    return turns if isinstance(turns, list) else []


def _goal_criteria(old: Any) -> Optional[List[Any]]:
    goal = old.get("goal_evaluation") if isinstance(old, dict) else None
    criteria = goal.get("criteria_evaluations") if isinstance(goal, dict) else None
    return criteria if isinstance(criteria, list) and criteria else None


def _convert_page(conn, rows, shapes: Counter) -> None:
    converted = {}
    for row in rows:
        new, shape = convert(row.test_output, _spec_turns(row.test_spec))
        shapes[shape] += 1
        converted[row.id] = new
    missing = [i for i, new in converted.items() if new is not None and not new.get("trace_id")]
    if missing:
        for result_id, trace_id in conn.execute(_FIRST_TRACES, {"ids": missing}):
            converted[result_id]["trace_id"] = trace_id
    conn.execute(
        _WRITE,
        [
            {"id": i, "output": None if new is None else json.dumps(new)}
            for i, new in converted.items()
        ],
    )
    criteria = [
        {"id": row.id, "criteria": json.dumps(found)}
        for row in rows
        if (found := _goal_criteria(row.test_output))
    ]
    if criteria:
        conn.execute(_GOAL_CRITERIA, criteria)


def _convert_scope(conn, org_id: str, project_id: Optional[str], page_size: int) -> Counter:
    shapes: Counter = Counter()
    after = _ZERO_ID
    scope = {"org_id": org_id, "project_id": project_id, "limit": page_size}
    while True:
        rows = conn.execute(_PAGE, {**scope, "after": after}).all()
        if not rows:
            return shapes
        _convert_page(conn, rows, shapes)
        after = rows[-1].id


_UNBIND = sa.text("""
    SELECT set_config('app.current_organization', '', false),
           set_config('app.current_project', '', false)
""")


def migrate(conn, page_size: int = _PAGE_SIZE) -> Counter:
    """Convert every scope's old outputs, a page at a time. Returns a count per shape."""
    shapes: Counter = Counter()
    try:
        for org_id, project_id in iter_tenant_scopes(conn, local=False):
            found = _convert_scope(conn, org_id, project_id, page_size)
            if found:
                logger.info("test outputs in %s/%s: %s", org_id, project_id, dict(found))
            shapes.update(found)
    finally:
        conn.execute(_UNBIND)
    return shapes


@contextmanager
def _autocommit_with_lock_timeout() -> Iterator[sa.engine.Connection]:
    with op.get_context().autocommit_block():
        conn = op.get_bind()
        conn.execute(sa.text(f"SET lock_timeout = '{_LOCK_TIMEOUT}'"))
        try:
            yield conn
        finally:
            conn.execute(sa.text("RESET lock_timeout"))


def upgrade() -> None:
    with _autocommit_with_lock_timeout() as conn:
        migrate(conn)


def downgrade() -> None:
    pass
