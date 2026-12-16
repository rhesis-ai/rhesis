"""The developer's approval of a session's plan and budget.

Only a person signed in to the app can give it, with one click on the session page. A coding
agent can propose a plan and budget (``update_session(approved=true)`` records that as a
proposal), but nothing it can call counts as the approval, so ``run_agent`` waits for the
developer. The developer also picks the session's approval mode there: with ``each_run`` an
approval covers one run, with ``each_create`` one create.
"""

from __future__ import annotations

import hashlib
import json
from datetime import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import (
    ApprovalMode,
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
#: ``db.info`` key prefix: this request already used up an approval.
_APPROVED_FOR_REQUEST = "dev_session_approved"


class ApprovalState:
    APPROVED = "approved"
    NEEDED = "needed"
    NO_BUDGET = "no_budget"
    NOT_NEEDED = "not_needed"


def approve_url(session_id: Any) -> str:
    return f"{session_url(session_id)}?{APPROVE_QUERY}"


#: The ids of what the agent created under the approved plan. Sending them back (the skill's
#: step after creating) records the plan's progress, not a new plan.
_PLAN_PROGRESS_FIELDS = ("requirement_ids", "metric_ids", "test_set_ids")


def plan_fingerprint(session: DevSession) -> str:
    """Changes whenever the stored plan does, so an approval can't carry over to a new plan."""
    plan = {k: v for k, v in (session.plan or {}).items() if k not in _PLAN_PROGRESS_FIELDS}
    body = json.dumps(plan, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(body.encode()).hexdigest()[:16]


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
    """An approval covers the plan and budget it was given for; changing the plan or raising
    the budget needs a new one."""
    data = event.data or {}
    approved = data.get("budget_usd")
    return (
        approved is not None
        and session.budget_usd is not None
        and float(session.budget_usd) <= float(approved) + 1e-9
        and data.get("plan_fingerprint") == plan_fingerprint(session)
    )


def _used_up(db: Session, session: DevSession, event: DevSessionEvent, mode: str) -> bool:
    """With ``each_run`` or ``each_create``, whether a run or create came after the approval."""
    per_step = (ApprovalMode.EACH_RUN.value, ApprovalMode.EACH_CREATE.value)
    if mode not in per_step or session.approval_mode != mode:
        return False
    last = dev_session_crud.last_created_at(
        db, session.id, test_runs=mode == ApprovalMode.EACH_RUN.value
    )
    return last is not None and last >= event.created_at


def _standing_approval(db: Session, session: DevSession, mode: str) -> Optional[DevSessionEvent]:
    event = developer_approval(_approvals(db, session))
    if event is None or not _covers(event, session) or _used_up(db, session, event, mode):
        return None
    return event


def is_approved(db: Session, session: DevSession) -> bool:
    """Whether a run may start."""
    return _standing_approval(db, session, ApprovalMode.EACH_RUN.value) is not None


def approval_view(db: Session, session: DevSession, can_decide: bool) -> Dict[str, Any]:
    """For the page: where the approval stands and what this viewer may do about it."""
    event = developer_approval(_approvals(db, session))
    active = session.status == DevSessionStatus.ACTIVE.value
    if (
        event is not None
        and _covers(event, session)
        and not _used_up(db, session, event, session.approval_mode)
    ):
        state = ApprovalState.APPROVED
    elif not active:
        state = ApprovalState.NOT_NEEDED
    elif session.budget_usd is None:
        state = ApprovalState.NO_BUDGET
    else:
        state = ApprovalState.NEEDED
    approved_at: Optional[datetime] = event.created_at if event is not None else None
    return {
        "state": state,
        "budget_usd": float(session.budget_usd) if session.budget_usd is not None else None,
        "plan_fingerprint": plan_fingerprint(session),
        "approved_budget_usd": (event.data or {}).get("budget_usd") if event else None,
        "approved_at": approved_at,
        "can_approve": can_decide and state == ApprovalState.NEEDED,
        "can_change_mode": can_decide and active,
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


def approve_in_browser(
    db: Session, session: DevSession, budget_usd: float, fingerprint: str
) -> DevSessionEvent:
    """The developer's click: approves the plan and budget the page showed them."""
    if session.status != DevSessionStatus.ACTIVE.value:
        raise session_ended(session.status)
    if session.budget_usd is None:
        raise DevSessionProblem(
            409,
            DevSessionError.APPROVAL_NEEDS_BUDGET,
            "There is no budget to approve yet.",
            "Ask the coding agent to propose a plan and a budget first.",
        )
    current = plan_fingerprint(session)
    if abs(float(session.budget_usd) - budget_usd) > 1e-9 or fingerprint != current:
        raise DevSessionProblem(
            409,
            DevSessionError.APPROVAL_STALE,
            "The plan or budget changed since this page loaded, so nothing was approved.",
            "Reload the page, review the new plan and budget, and approve again.",
        )
    data = {
        "approved": "plan and budget",
        "budget_usd": float(session.budget_usd),
        "plan_fingerprint": current,
        "by": ApprovedBy.DEVELOPER.value,
    }
    event = dev_session_crud.add_event(db, session, SessionEventKind.APPROVAL.value, data)
    db.commit()
    return event


def set_approval_mode(db: Session, session: DevSession, mode: ApprovalMode) -> None:
    """The developer's choice on the session page; agents can't change it."""
    if session.status != DevSessionStatus.ACTIVE.value:
        raise session_ended(session.status)
    session.approval_mode = mode.value
    db.commit()


def forget_request_approvals(db: Session) -> None:
    """At the start of a request: approvals used up by an earlier one don't carry over."""
    for key in [k for k in db.info if str(k).startswith(_APPROVED_FOR_REQUEST)]:
        db.info.pop(key, None)


def require_approval_to_create(db: Session, session: DevSession, test_runs: bool) -> None:
    """For rows made under a session in ``each_run`` (test runs) or ``each_create`` (anything
    else) mode: one approval per request.

    Raised as an HTTPException because it fires inside a flush, and route wrappers turn
    any other error raised there into a 500.
    """
    mode = ApprovalMode.EACH_RUN if test_runs else ApprovalMode.EACH_CREATE
    flag = f"{_APPROVED_FOR_REQUEST}:{mode.value}"
    if session.approval_mode != mode.value or db.info.get(flag):
        return
    if _standing_approval(db, session, mode.value) is None:
        what = "run" if test_runs else "create"
        raise DevSessionProblem(
            409,
            DevSessionError.NOT_APPROVED,
            f"The developer asked to approve each {what} in this session, and this one is not "
            "approved, so nothing was saved.",
            f"Tell the developer what you want to {what}, send them {approve_url(session.id)} "
            "and wait for their approval there, then try again.",
            extra={"approve_url": approve_url(session.id)},
        ).http()
    db.info[flag] = True
