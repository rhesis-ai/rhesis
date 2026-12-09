"""The session page: everything one session did, in one response (contract 11).

Unlike ``get_session``, which is sized for an agent's context, this is for people: full
texts, every run with its failure groups, every comparison and every item.
"""

from collections import defaultdict
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import DevSessionStatus, EntityType, SessionEventKind
from rhesis.backend.app.crud import dev_session as dev_session_crud
from rhesis.backend.app.crud import project as project_crud
from rhesis.backend.app.crud.run_comparison import get_session_comparisons
from rhesis.backend.app.crud.test_result import get_unjudged_results
from rhesis.backend.app.crud.test_run import get_session_runs
from rhesis.backend.app.models.dev_session import DevSession, DevSessionEvent
from rhesis.backend.app.services.dev_run.estimate import session_spent
from rhesis.backend.app.services.dev_run.failures import (
    LIST_SAMPLES,
    PAGE_SIZE,
    REASON_CHARS,
    clip,
    failure_groups,
    group_view,
    labels_for,
    test_labels,
)
from rhesis.backend.app.services.dev_run.summary import run_summary
from rhesis.backend.app.services.dev_session.approval import approval_view

# Each part is capped so a long session still loads quickly.
MAX_EVENTS = 200
MAX_ENTRIES = 20

_PAGE_EVENTS = (
    SessionEventKind.READ,
    SessionEventKind.APPROVAL,
    SessionEventKind.CHANGE,
    SessionEventKind.NOTE,
    SessionEventKind.BUDGET_STOP,
)
# Item types whose rows have a name worth listing; tests are only counted.
_NAMED: Dict[str, type] = {
    EntityType.TEST_SET.value: models.TestSet,
    EntityType.METRIC.value: models.Metric,
    EntityType.REQUIREMENT.value: models.Requirement,
    EntityType.SAVED_TARGET.value: models.SavedTarget,
    EntityType.TEST_RUN.value: models.TestRun,
    EntityType.TAG.value: models.Tag,
    models.Endpoint.__name__: models.Endpoint,
}
# Where each host shows one commit, after https://<host>/<org>/<repo>.
_COMMIT_PATHS = {
    "github.com": "/commit/",
    "gitlab.com": "/-/commit/",
    "bitbucket.org": "/commits/",
}


def _repo_web(key: Optional[str]) -> Optional[str]:
    if not key or key.split("/", 1)[0] not in _COMMIT_PATHS:
        return None
    return f"https://{key}"


def _commit_url(key: Optional[str], sha: Optional[str]) -> Optional[str]:
    web = _repo_web(key)
    if web is None or not sha:
        return None
    return f"{web}{_COMMIT_PATHS[key.split('/', 1)[0]]}{sha}"


def _read(events: List[DevSessionEvent]) -> Optional[Dict[str, Any]]:
    """Every file read, once each with its latest reason, and the latest summary."""
    files: Dict[str, Optional[str]] = {}
    summary = None
    for event in events:
        for entry in event.data.get("files", []):
            files[entry["path"]] = entry.get("why") or files.get(entry["path"])
        summary = event.data.get("summary") or summary
    if not files and summary is None:
        return None
    return {"files": [{"path": p, "why": w} for p, w in files.items()], "summary": summary}


def _budget_stop(session: DevSession, events: List[DevSessionEvent]) -> Optional[Dict[str, Any]]:
    """The last refusal, unless a later approval raised the budget past it."""
    if session.status != DevSessionStatus.ACTIVE.value:
        return None
    for event in reversed(events):
        if event.kind == SessionEventKind.APPROVAL.value:
            return None
        if event.kind == SessionEventKind.BUDGET_STOP.value:
            return {**event.data, "at": event.created_at}
    return None


def _named(db: Session, model: type, ids: List[Any]) -> List[Dict[str, Any]]:
    names = dev_session_crud.names_by_id(db, model, ids)
    return [{"id": str(i), "name": names[str(i)]} for i in ids if str(i) in names]


def _plan(db: Session, plan: Optional[dict]) -> Optional[Dict[str, Any]]:
    """The plan with its ids resolved to names; deleted objects drop out."""
    if not plan:
        return None
    return {
        "summary": plan.get("summary"),
        "flows": plan.get("flows") or [],
        "probes": plan.get("probes") or [],
        "first_check": plan.get("first_check"),
        "requirements": _named(db, models.Requirement, plan.get("requirement_ids") or []),
        "metrics": _named(db, models.Metric, plan.get("metric_ids") or []),
        "test_sets": _named(db, models.TestSet, plan.get("test_set_ids") or []),
    }


def _unjudged_reason(test_metrics: Any) -> Optional[str]:
    """Why no check gave a verdict: the first metric's own reason."""
    for entry in ((test_metrics or {}).get("metrics") or {}).values():
        if isinstance(entry, dict) and entry.get("is_successful") is None:
            return clip(entry.get("reason"), REASON_CHARS)
    return None


def _not_judged(db: Session, test_run: models.TestRun) -> Dict[str, Any]:
    """Conversations that ran but that no check judged, so they neither pass nor fail."""
    rows, total = get_unjudged_results(db, test_run.id, LIST_SAMPLES)
    labels = test_labels(db, (str(test_id) for test_id, *_ in rows))
    samples = [
        {
            "test": labels.get(str(test_id), str(test_id)),
            "repeat": repeat,
            "trace_id": trace_id,
            "reason": _unjudged_reason(metrics),
        }
        for test_id, repeat, metrics, trace_id in rows
    ]
    return {"count": total, "samples": samples}


def _failures(db: Session, test_run: models.TestRun) -> Dict[str, Any]:
    groups = failure_groups(db, test_run.id)
    shown = groups[:PAGE_SIZE]
    labels = labels_for(db, shown, LIST_SAMPLES)
    return {
        "failures": [group_view(g, labels, samples=LIST_SAMPLES) for g in shown],
        "failure_groups": len(groups),
        "not_judged_samples": _not_judged(db, test_run),
    }


def _run(db: Session, test_run: models.TestRun) -> Dict[str, Any]:
    summary = run_summary(db, test_run)
    summary.pop("failures", None)
    summary.pop("more_groups", None)
    configuration = test_run.test_configuration
    test_set = configuration.test_set if configuration else None
    view = {
        "created_at": test_run.created_at,
        "test_set": {"id": str(test_set.id), "name": test_set.name} if test_set else None,
        **summary,
    }
    if "verdict" in summary:  # finished: groups to read
        view.update(_failures(db, test_run))
    return view


def _comparison(comparison: models.RunComparison) -> Dict[str, Any]:
    return {
        "id": str(comparison.id),
        "created_at": comparison.created_at,
        "test_run_id": str(comparison.test_run_id),
        "baseline_run_id": str(comparison.baseline_run_id),
        "baseline_kind": comparison.baseline_kind,
        "verdict": comparison.verdict,
        "result": comparison.result,
    }


def _items(db: Session, session: DevSession) -> List[Dict[str, Any]]:
    by_group: Dict[tuple, List[Any]] = defaultdict(list)
    for item in dev_session_crud.session_items(db, session.id):
        by_group[(item.role, item.entity_type)].append(item.entity_id)
    groups = []
    for (role, entity_type), ids in sorted(by_group.items()):
        model = _NAMED.get(entity_type)
        entries = _named(db, model, ids[:MAX_ENTRIES]) if model else []
        groups.append(
            {"role": role, "entity_type": entity_type, "count": len(ids), "entries": entries}
        )
    return groups


def session_page(db: Session, session: DevSession, can_approve: bool = False) -> Dict[str, Any]:
    """``can_approve``: the viewer is a person signed in to the app, who alone may approve."""
    events = dev_session_crud.events_of_kinds(
        db, session.id, [kind.value for kind in _PAGE_EVENTS], MAX_EVENTS
    )
    by_kind: Dict[str, List[DevSessionEvent]] = defaultdict(list)
    for event in events:
        by_kind[event.kind].append(event)
    key = session.repo.get("key")
    project = project_crud.find_project(db, str(session.project_id))
    return {
        "id": session.id,
        "user_id": session.user_id,
        "project_id": session.project_id,
        "title": session.title,
        "status": session.status,
        "approval_mode": session.approval_mode,
        "budget_usd": session.budget_usd,
        "created_at": session.created_at,
        "ended_at": session.ended_at,
        "request": session.request,
        "project": {"id": session.project_id, "name": project.name},
        "repo": {"name": session.repo.get("name"), "key": key, "web_url": _repo_web(key)},
        "spent_usd": session_spent(db, session),
        "budget_stop": _budget_stop(session, events),
        "approval": approval_view(db, session, can_approve),
        "read": _read(by_kind[SessionEventKind.READ.value]),
        "plan": _plan(db, session.plan),
        "runs": [_run(db, run) for run in get_session_runs(db, session.id)],
        "comparisons": [_comparison(c) for c in get_session_comparisons(db, session.id)],
        "changes": [
            {
                "at": event.created_at,
                "files": event.data.get("files", []),
                "summary": event.data.get("summary"),
                "sha": event.data.get("sha"),
                "commit_url": _commit_url(key, event.data.get("sha")),
            }
            for event in by_kind[SessionEventKind.CHANGE.value]
        ],
        "notes": [
            {"at": event.created_at, "text": event.data.get("text")}
            for event in by_kind[SessionEventKind.NOTE.value]
        ],
        "items": _items(db, session),
    }
