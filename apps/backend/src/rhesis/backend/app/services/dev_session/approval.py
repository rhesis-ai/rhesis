"""The developer's approval of a session's plan and budget.

Only a person signed in to the app can give it, with one click on the session page. A coding
agent can propose a plan and budget (``update_session(approved=true)`` records that as a
proposal), but nothing it can call counts as the approval, so ``run_agent`` waits for the
developer.
"""

from __future__ import annotations

from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import (
    ApprovedBy,
    DevSessionError,
    DevSessionStatus,
    SessionEventKind,
)
from rhesis.backend.app.crud import dev_session as dev_session_crud
from rhesis.backend.app.models.dev_session import DevSession, DevSessionEvent
from rhesis.backend.app.services.dev_session.errors import DevSessionProblem, session_ended
from rhesis.backend.app.services.dev_session.service import session_url

#: Query that opens the session page on the Plan tab with the Approve button in view.
APPROVE_QUERY = "approve=1"
_RECENT_APPROVALS = 50


class ApprovalState:
    APPROVED = "approved"
    NEEDED = "needed"
    NO_BUDGET = "no_budget"
    NOT_NEEDED = "not_needed"


def approve_url(session_id: Any) -> str:
    return f"{session_url(session_id)}?{APPROVE_QUERY}"


def _approvals(db: Session, session: DevSession) -> List[DevSessionEvent]:
    return dev_session_crud.events_of_kinds(
        db, session.id, [SessionEventKind.APPROVAL.value], _RECENT_APPROVALS
    )


def developer_approval(events: List[DevSessionEvent]) -> Optional[DevSessionEvent]:
    """The newest approval given in the browser. Agents cannot write ``by``: the event data
    they may log forbids extra fields."""
    for event in reversed(events):
        if (event.data or {}).get("by") == ApprovedBy.DEVELOPER.value:
            return event
    return None


def _covers(event: DevSessionEvent, session: DevSession) -> bool:
    """An approval covers the budget it was given for; raising it needs a new one."""
    approved = (event.data or {}).get("budget_usd")
    return (
        approved is not None
        and session.budget_usd is not None
        and (float(session.budget_usd) <= float(approved) + 1e-9)
    )


def is_approved(db: Session, session: DevSession) -> bool:
    event = developer_approval(_approvals(db, session))
    return event is not None and _covers(event, session)


def approval_view(db: Session, session: DevSession, can_click: bool) -> Dict[str, Any]:
    """For the page: where the approval stands and whether this viewer may give it."""
    event = developer_approval(_approvals(db, session))
    if event is not None and _covers(event, session):
        state = ApprovalState.APPROVED
    elif session.status != DevSessionStatus.ACTIVE.value:
        state = ApprovalState.NOT_NEEDED
    elif session.budget_usd is None:
        state = ApprovalState.NO_BUDGET
    else:
        state = ApprovalState.NEEDED
    approved_at: Optional[datetime] = event.created_at if event is not None else None
    return {
        "state": state,
        "budget_usd": float(session.budget_usd) if session.budget_usd is not None else None,
        "approved_budget_usd": (event.data or {}).get("budget_usd") if event else None,
        "approved_at": approved_at,
        "can_approve": can_click and state == ApprovalState.NEEDED,
    }


def waiting_for_developer(session: DevSession) -> Dict[str, Any]:
    """What an agent is told after proposing: the link, and to wait."""
    url = approve_url(session.id)
    return {
        "state": ApprovalState.NEEDED,
        "url": url,
        "next_step": (
            "Your plan and budget are recorded as a proposal. Send the developer this link and "
            f"wait: they approve with one click on the session page ({url}). run_agent "
            "answers not_approved until then."
        ),
    }


def approve_in_browser(db: Session, session: DevSession) -> DevSessionEvent:
    """The developer's click: approves the plan and the session's current budget."""
    if session.status != DevSessionStatus.ACTIVE.value:
        raise session_ended(session.status)
    if session.budget_usd is None:
        raise DevSessionProblem(
            409,
            DevSessionError.APPROVAL_NEEDS_BUDGET,
            "There is no budget to approve yet.",
            "Ask the coding agent to propose a plan and a budget first.",
        )
    data = {
        "approved": "plan and budget",
        "budget_usd": float(session.budget_usd),
        "by": ApprovedBy.DEVELOPER.value,
    }
    event = dev_session_crud.add_event(db, session, SessionEventKind.APPROVAL.value, data)
    db.commit()
    return event
