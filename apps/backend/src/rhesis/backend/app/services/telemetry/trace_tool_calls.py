"""A trace's tool calls as a test's expected tool calls.

Read with the SDK from the trace evaluation reads, so copied calls are exactly what the
tool-calls rule compares: recorded calls win over reported ones, and each turn's calls are
those under its root.
"""

from typing import Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.schemas.telemetry import TraceToolCalls
from rhesis.backend.app.services.telemetry.evaluation_trace import stored_evaluation_trace


def trace_tool_calls(
    db: Session, trace_id: str, organization_id: str, project_id: str
) -> Optional[TraceToolCalls]:
    """The trace's calls, as a whole and per turn, or None when nothing is stored."""
    trace = stored_evaluation_trace(db, trace_id, organization_id, project_id)
    if trace is None:
        return None
    per_turn = trace.tool_calls_per_turn()
    return TraceToolCalls.model_validate(
        {
            "tool_calls": [call.model_dump() for call in trace.expected_tool_calls()],
            "per_turn": (
                None
                if per_turn is None
                else [[call.model_dump() for call in turn] for turn in per_turn]
            ),
            "turns": len(per_turn) if per_turn is not None else 1,
        }
    )
