"""A dev session's lifecycle: start, read, update (keep or discard) and the timeline.

Callers run these with the session scoped to the session's project.
"""

import re
from collections import defaultdict
from datetime import datetime, timezone
from decimal import Decimal
from typing import Optional

from pydantic import BaseModel, ValidationError
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.config.settings import get_frontend_settings
from rhesis.backend.app.constants import (
    CLIENT_SESSION_EVENT_KINDS,
    DevSessionError,
    DevSessionStatus,
    EntityType,
    SessionEventKind,
)
from rhesis.backend.app.crud import dev_session as dev_session_crud
from rhesis.backend.app.crud import project as project_crud
from rhesis.backend.app.models.dev_session import DevSession, DevSessionEvent
from rhesis.backend.app.schemas.dev_session import (
    ApprovalEventData,
    ChangeEventData,
    DevSessionRead,
    DevSessionStart,
    DevSessionUpdate,
    NoteEventData,
    ReadEventData,
)
from rhesis.backend.app.services.dev_run.failures import clip
from rhesis.backend.app.services.dev_session.errors import DevSessionProblem, session_ended
from rhesis.backend.app.utils.crud_utils import bulk_delete_by_ids

RECENT_EVENTS = 20
#: A title made from the request fits one line of the session page's heading.
_TITLE_LENGTH = 80
# get_session stays under 1,200 tokens: each part of it is capped here.
_LINE_TEXT = 64
_REQUEST_TEXT = 200
_PLAN_TEXT = 160
_PLAN_LIST = 3

_EVENT_DATA: dict[SessionEventKind, type[BaseModel]] = {
    SessionEventKind.READ: ReadEventData,
    SessionEventKind.CHANGE: ChangeEventData,
    SessionEventKind.NOTE: NoteEventData,
    SessionEventKind.APPROVAL: ApprovalEventData,
}

# Runs first, so their results go before the tests and metrics they point at.
DISCARD_ORDER: tuple[tuple[str, type], ...] = (
    (EntityType.TEST_RUN.value, models.TestRun),
    (EntityType.TEST_SET.value, models.TestSet),
    (EntityType.TEST.value, models.Test),
    (EntityType.METRIC.value, models.Metric),
    (EntityType.SAVED_TARGET.value, models.SavedTarget),
    (EntityType.REQUIREMENT.value, models.Requirement),
    (EntityType.TAG.value, models.Tag),
)


def session_url(session_id) -> str:
    return f"{get_frontend_settings().url.rstrip('/')}/sessions/{session_id}"


def _money(value: Optional[float]) -> Optional[Decimal]:
    return None if value is None else Decimal(str(round(value, 4)))


def _title_from(request: str) -> str:
    """The request's first sentence, cut at a word to fit a page heading."""
    text = request.strip()
    first = re.split(r"(?<=[.!?])\s|\n", text, maxsplit=1)[0] if text else request
    if len(first) <= _TITLE_LENGTH:
        return first
    return first[: _TITLE_LENGTH - 1].rsplit(" ", 1)[0].rstrip(",;:") + "…"


def start_session(
    db: Session,
    payload: DevSessionStart,
    *,
    repo: dict,
    project: models.Project,
    user_id: str,
) -> DevSession:
    session = dev_session_crud.create_dev_session(
        db,
        organization_id=project.organization_id,
        project_id=project.id,
        user_id=user_id,
        title=payload.title or _title_from(payload.request),
        request=payload.request,
        repo=repo,
        budget_usd=_money(payload.budget_usd),
    )
    db.commit()
    return session


# --- Reading -----------------------------------------------------------------------------


def _clip(text: Optional[str], limit: int = _LINE_TEXT) -> str:
    return clip(text, limit) or ""


def _files(files: list) -> str:
    names = [_clip(f["path"] if isinstance(f, dict) else str(f), 60) for f in files]
    shown = ", ".join(names[:3])
    return shown + (f" and {len(names) - 3} more" if len(names) > 3 else "")


def _event_text(kind: str, data: dict) -> str:
    if kind == SessionEventKind.READ:
        count = len(data.get("files", []))
        return f"{count} file{'' if count == 1 else 's'}. {_clip(data.get('summary'))}"
    if kind == SessionEventKind.CHANGE:
        return f"{_files(data.get('files', []))}. {_clip(data.get('summary'))}"
    if kind == SessionEventKind.NOTE:
        return _clip(data.get("text"))
    if kind == SessionEventKind.APPROVAL:
        who = "by the developer" if data.get("by") else "proposed by the agent"
        reply = f' ("{data["reply"]}")' if data.get("reply") else ""
        return (
            f"{data.get('approved', 'plan and budget')}, {data.get('budget_usd')} USD, {who}{reply}"
        )
    if kind == SessionEventKind.PLAN:
        return _clip(data.get("summary"))
    if kind == SessionEventKind.RUN:
        return f"{data.get('test_run_id')}, {data.get('passed')}/{data.get('of')} passed"
    if kind == SessionEventKind.COMPARISON:
        return f"{data.get('comparison_id')}, {data.get('verdict')}"
    if kind == SessionEventKind.BUDGET_STOP:
        return f"needs {data.get('needed_usd')} USD, {data.get('left_usd')} left"
    return ""


def event_line(event: DevSessionEvent) -> str:
    """One line per event: when, what kind, and the gist."""
    when = event.created_at.astimezone(timezone.utc).strftime("%m-%d %H:%M")
    text = _clip(_event_text(event.kind, event.data or {}), _LINE_TEXT).rstrip(". ")
    return f"{when} {event.kind}: {text}"


def _compact_plan(plan: Optional[dict]) -> Optional[dict]:
    """The plan with text clipped, three of each list and counts for the ids the agent does
    not run with; the page has all of it."""
    if not plan:
        return plan
    return {
        "summary": _clip(plan.get("summary"), _PLAN_TEXT),
        "flows": [
            {
                "name": _clip(f.get("name"), 40),
                "risk": f.get("risk"),
                "why": _clip(f.get("why"), 50),
            }
            for f in (plan.get("flows") or [])[:_PLAN_LIST]
        ],
        "requirements": len(plan.get("requirement_ids") or []),
        "metrics": len(plan.get("metric_ids") or []),
        "test_set_ids": (plan.get("test_set_ids") or [])[:_PLAN_LIST],
        "probes": [_clip(p.get("name"), 40) for p in (plan.get("probes") or [])[:_PLAN_LIST]],
        "first_check": plan.get("first_check"),
    }


def _item_counts(db: Session, session_id) -> dict[str, dict[str, int]]:
    counts: dict[str, dict[str, int]] = defaultdict(dict)
    for role, entity_type, count in dev_session_crud.item_counts(db, session_id):
        counts[role][entity_type] = count
    return dict(counts)


def session_header(session: DevSession) -> dict:
    """The session's ``DevSessionRead`` fields."""
    return {
        name: getattr(session, name)
        for name in DevSessionRead.model_fields
        if name != "permitted_actions"
    }


def session_detail(db: Session, session: DevSession) -> dict:
    """What ``get_session`` returns. Runs and comparisons are in the events; the page
    lists them all."""
    events = dev_session_crud.events_of_kinds(db, session.id, None, RECENT_EVENTS)
    project = project_crud.find_project(db, str(session.project_id))
    return {
        **session_header(session),
        "url": session_url(session.id),
        "request": _clip(session.request, _REQUEST_TEXT),
        "project": {"id": session.project_id, "name": project.name},
        "repo": {"name": session.repo.get("name"), "key": session.repo.get("key")},
        "plan": _compact_plan(session.plan),
        "events": [event_line(event) for event in events],
        "event_count": dev_session_crud.count_events(db, session.id),
        "items": _item_counts(db, session.id),
    }


# --- Updating ----------------------------------------------------------------------------


def _change_status(
    db: Session, session: DevSession, status: DevSessionStatus, organization_id: str, user_id: str
) -> None:
    allowed = {
        DevSessionStatus.ACTIVE.value: {DevSessionStatus.KEPT, DevSessionStatus.DISCARDED},
        DevSessionStatus.KEPT.value: {DevSessionStatus.DISCARDED},
    }
    if status.value == session.status:
        return
    if status not in allowed.get(session.status, set()):
        raise DevSessionProblem(
            409,
            DevSessionError.INVALID_STATUS_CHANGE,
            f"A {session.status} session cannot become {status.value}.",
            "Start a new session with start_session.",
        )
    if status == DevSessionStatus.DISCARDED:
        discard_created(db, session, organization_id, user_id)
    session.status = status.value
    session.ended_at = session.ended_at or datetime.now(timezone.utc)


def discard_created(db: Session, session: DevSession, organization_id: str, user_id: str) -> None:
    """Soft-delete everything the session created, through the usual cascades, so the
    recycle bin can bring it back. Items it only used are left alone."""
    by_type: dict[str, list] = defaultdict(list)
    for entity_type, entity_id in dev_session_crud.created_items(db, session.id):
        by_type[entity_type].append(entity_id)
    for entity_type, model in DISCARD_ORDER:
        if by_type.get(entity_type):
            bulk_delete_by_ids(db, model, by_type[entity_type], organization_id, user_id)


def _apply_fields(db: Session, session: DevSession, payload: DevSessionUpdate) -> None:
    if payload.title is not None:
        session.title = payload.title
    if payload.plan is not None:
        session.plan = payload.plan.model_dump(mode="json")
        dev_session_crud.add_event(db, session, SessionEventKind.PLAN.value, session.plan)
    if payload.budget_usd is not None:
        session.budget_usd = _money(payload.budget_usd)
    if payload.approved:
        _record_approval(db, session, payload)


def _record_approval(db: Session, session: DevSession, payload: DevSessionUpdate) -> None:
    """An agent's approved=true is a proposal: the plan and budget it wants approved. Only
    the developer's click on the session page approves (``approval.approve_in_browser``)."""
    if session.budget_usd is None:
        raise DevSessionProblem(
            422,
            DevSessionError.APPROVAL_NEEDS_BUDGET,
            "An approval needs the budget the developer agreed to.",
            "Pass budget_usd with approved=true.",
        )
    approval = ApprovalEventData(budget_usd=float(session.budget_usd))
    dev_session_crud.add_event(db, session, SessionEventKind.APPROVAL.value, approval.model_dump())


def update_session(
    db: Session,
    session: DevSession,
    payload: DevSessionUpdate,
    organization_id: str,
    user_id: str,
) -> DevSession:
    edits = payload.model_dump(exclude_unset=True, exclude={"status"})
    if edits and session.status != DevSessionStatus.ACTIVE.value:
        raise session_ended(session.status)
    _apply_fields(db, session, payload)
    if payload.status is not None:
        _change_status(db, session, payload.status, organization_id, user_id)
    db.commit()
    return session


def log_event(
    db: Session, session: DevSession, kind: SessionEventKind, data: dict
) -> DevSessionEvent:
    """A timeline entry the agent writes: what it read, changed, noted or had approved."""
    if session.status != DevSessionStatus.ACTIVE.value:
        raise session_ended(session.status)
    if kind not in CLIENT_SESSION_EVENT_KINDS:
        raise DevSessionProblem(
            422,
            DevSessionError.INVALID_EVENT_KIND,
            f"{kind.value} events are written by Rhesis.",
            "Log read, change, note or approval.",
        )
    try:
        clean = _EVENT_DATA[kind].model_validate(data).model_dump(exclude_none=True)
    except ValidationError as error:
        raise DevSessionProblem(
            422,
            DevSessionError.INVALID_EVENT_KIND,
            f"The data does not fit a {kind.value} event: {error.errors()[0]['msg']}.",
            "See log_session's description for each kind's data.",
        ) from error
    event = dev_session_crud.add_event(db, session, kind.value, clean)
    db.commit()
    return event
