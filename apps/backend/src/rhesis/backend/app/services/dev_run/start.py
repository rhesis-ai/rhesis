"""``run_agent``: run a session's test set on the developer's local agent (contract 7.1).

The run is tagged local, carries the code the agent reported, repeats each test inside one
run, and is refused before anything is spent when its estimate does not fit the budget.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, Optional

import anyio
from sqlalchemy.orm import Session

from rhesis.backend.app.constants import (
    DevRunError,
    DevSessionStatus,
    EntityType,
    ExecutionMode,
    RunOrigin,
    SessionEventKind,
    SessionItemRole,
)
from rhesis.backend.app.crud import dev_session as dev_session_crud
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.models.dev_session import DevSession
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.models.test import Test, test_test_set_association
from rhesis.backend.app.models.test_set import TestSet, test_set_metric_association
from rhesis.backend.app.models.user import User
from rhesis.backend.app.schemas.dev_run import RunAgentRequest, RunEstimate, RunStarted
from rhesis.backend.app.services.connector.manager import connection_manager
from rhesis.backend.app.services.dev_run.check import function_name_of, registered_functions
from rhesis.backend.app.services.dev_run.code_version import read_agent, upsert_code_version
from rhesis.backend.app.services.dev_run.effects import PROBES_KEY
from rhesis.backend.app.services.dev_run.estimate import RunShape, estimate_run
from rhesis.backend.app.services.dev_run.origin import DEV_RUN_KEY, dev_run_attributes
from rhesis.backend.app.services.dev_session.errors import DevSessionProblem, session_ended
from rhesis.backend.app.services.dev_session.repo import session_environment
from rhesis.backend.app.services.dev_session.service import session_url
from rhesis.backend.app.services.run_metrics import run_metric_entries
from rhesis.backend.app.services.test_set import (
    REPEATS_KEY,
    execute_test_set_on_endpoint,
    filter_tests_by_tags,
)
from rhesis.backend.jobs.execution.batch.context import DEFAULT_BATCH_CONCURRENCY
from rhesis.environments import is_local_environment

#: test_configuration.attributes key the execution reads (jobs/execution/modes.py).
EXECUTION_MODE_KEY = "execution_mode"
_FIX_CONNECT = (
    "Add @endpoint to the agent's entry function, run rhesis connect in this checkout (it writes "
    "RHESIS_ENVIRONMENT={environment} and the keys), start the agent with them, then call "
    "check_agent."
)


def _problem(status: int, code: DevRunError, message: str, fix: str, **extra) -> DevSessionProblem:
    return DevSessionProblem(status, code, message, fix, extra=extra or None)


def resolve_endpoint(db: Session, session: DevSession, request: RunAgentRequest) -> Endpoint:
    """The local SDK endpoint of the function, or the endpoint named by id."""
    if request.endpoint_id:
        try:
            endpoint_id = uuid.UUID(request.endpoint_id)
        except ValueError:
            endpoint_id = None
        endpoint = db.get(Endpoint, endpoint_id) if endpoint_id else None
        if endpoint is None or endpoint.project_id != session.project_id:
            raise _problem(
                404,
                DevRunError.ENDPOINT_NOT_FOUND,
                "No endpoint with this id in the session's project.",
                "Pass function instead: the name of the @endpoint function.",
            )
        return endpoint
    environment = session_environment(session)
    endpoints = registered_functions(db, session.project_id, environment)
    for endpoint in endpoints:
        if function_name_of(endpoint) == request.function:
            return endpoint
    known = sorted(filter(None, (function_name_of(e) for e in endpoints)))
    listed = f" Registered: {', '.join(known)}." if known else ""
    elsewhere = _environments_serving(db, session, request.function, environment)
    if elsewhere:
        listed += (
            f" It is registered in {', '.join(elsewhere)}: another checkout, or an agent "
            "process that did not load this checkout's RHESIS_ENVIRONMENT."
        )
    raise _problem(
        404,
        DevRunError.FUNCTION_NOT_FOUND,
        f"No function {request.function!r} has registered in environment {environment}.{listed}",
        _FIX_CONNECT.format(environment=environment),
    )


def _environments_serving(
    db: Session, session: DevSession, function: Optional[str], environment: str
) -> list:
    """Other local environments where the function is registered, to explain a miss."""
    rows = db.query(Endpoint).filter(
        Endpoint.project_id == session.project_id, Endpoint.environment != environment
    )
    return sorted(
        {
            e.environment
            for e in rows
            if is_local_environment(e.environment) and function_name_of(e) == function
        }
    )


def _resolve_tests(
    db: Session, session: DevSession, request: RunAgentRequest
) -> tuple[TestSet, list]:
    test_set = test_set_crud.resolve_test_set(
        request.test_set_id, db, organization_id=str(session.organization_id)
    )
    if test_set is None:
        raise _problem(
            404,
            DevRunError.TEST_SET_NOT_FOUND,
            "No test set with this id.",
            "Pass the id create_test_set_bulk returned, or find it with list_test_sets.",
        )
    in_set = (
        db.query(Test)
        .join(test_test_set_association, test_test_set_association.c.test_id == Test.id)
        .filter(test_test_set_association.c.test_set_id == test_set.id)
        .all()
    )
    tests = filter_tests_by_tags(db, test_set.id, in_set, request.tests_tagged)
    if not tests:
        raise _problem(
            422,
            DevRunError.NO_TESTS,
            f"Test set {test_set.name!r} has no tests to run"
            + (f" tagged {', '.join(request.tests_tagged)}." if request.tests_tagged else "."),
            "Add tests with add_tests_bulk, or drop tests_tagged.",
        )
    return test_set, tests


def _metric_count(db: Session, test_set: TestSet, request: RunAgentRequest) -> int:
    if request.metrics:
        return len(request.metrics)
    count = (
        db.query(test_set_metric_association)
        .filter(test_set_metric_association.c.test_set_id == test_set.id)
        .count()
    )
    return max(count, 1)


def choose_probes(agent: Dict[str, Any], requested: Optional[list]) -> list[Dict[str, Any]]:
    """The probes the run reads: those asked for, else every one the agent registered."""
    registered = {p["name"]: p for p in agent.get("probes") or [] if p.get("name")}
    if requested is None:
        return list(registered.values())
    unknown = [name for name in requested if name not in registered]
    if unknown:
        listed = f" Registered: {', '.join(sorted(registered))}." if registered else ""
        raise _problem(
            422,
            DevRunError.PROBE_NOT_FOUND,
            f"The agent registered no probe named {', '.join(unknown)}.{listed}",
            "Decorate the function with @probe in the agent, restart it, then call "
            "check_agent; or leave probes out to read every registered probe.",
        )
    return [registered[name] for name in dict.fromkeys(requested)]


def execution_text(probes: list[Dict[str, Any]]) -> tuple[bool, str]:
    """Whether the run goes one test at a time, and the estimate's sentence saying why."""
    shared = [p["name"] for p in probes if not p.get("partitioned")]
    if shared:
        return True, f"sequential, because probe {', '.join(shared)} is not partitioned"
    return False, f"parallel, up to {DEFAULT_BATCH_CONCURRENCY} conversations at a time"


def plan_estimate(
    db: Session, user: User, session: DevSession, request: RunAgentRequest, agent: Dict[str, Any]
) -> tuple[Endpoint, TestSet, RunEstimate, bool]:
    """The run's endpoint, test set and estimate, and whether it must go one test at a time."""
    endpoint = resolve_endpoint(db, session, request)
    test_set, tests = _resolve_tests(db, session, request)
    probes = choose_probes(agent, request.probes)
    sequential, execution = execution_text(probes)
    shape = RunShape(
        tests=tests,
        repeats=request.repeats,
        metrics=_metric_count(db, test_set, request),
        concurrency=1 if sequential else DEFAULT_BATCH_CONCURRENCY,
    )
    estimate = estimate_run(db, user, session, endpoint, shape, execution, request.dry_run)
    estimate.probes = [p["name"] for p in probes]
    return endpoint, test_set, estimate, sequential


def has_approval(db: Session, session: DevSession) -> bool:
    """An approval the developer gave in their own words; a budget alone is not one."""
    events = dev_session_crud.events_of_kinds(
        db, session.id, [SessionEventKind.APPROVAL.value], limit=20
    )
    return any((event.data or {}).get("reply") for event in events)


def _refuse_over_budget(db: Session, session: DevSession, estimate: RunEstimate, cap) -> None:
    budget = estimate.budget
    needed = estimate.cost_usd.high
    if session.budget_usd is None:
        raise _problem(
            409,
            DevRunError.NO_BUDGET,
            "This session has no budget yet, so nothing can run.",
            "Ask the developer for a budget, then call update_session with budget_usd and "
            "approved=true.",
        )
    if not has_approval(db, session):
        raise _problem(
            409,
            DevRunError.NOT_APPROVED,
            "The developer has not approved the plan and budget yet, so nothing can run.",
            "Show them the plan and the budget, end your turn with one question, and when they "
            "say yes call update_session(budget_usd, approved=true, developer_reply=<their "
            "words>).",
        )
    if cap is not None and needed > cap:
        raise _problem(
            402,
            DevRunError.OVER_BUDGET,
            f"The run could cost up to {needed:.2f} USD, above max_cost_usd {cap:.2f}.",
            "Run fewer tests or repeats, or raise max_cost_usd.",
            needed_usd=needed,
            left_usd=budget.left_usd,
        )
    if budget.fits:
        return
    dev_session_crud.add_event(
        db,
        session,
        SessionEventKind.BUDGET_STOP.value,
        {"needed_usd": needed, "left_usd": budget.left_usd},
    )
    db.commit()
    raise _problem(
        402,
        DevRunError.OVER_BUDGET,
        f"The run could cost up to {needed:.2f} USD and {budget.left_usd:.2f} USD is left.",
        "Ask the developer to raise the budget with update_session(budget_usd=...), or run "
        "fewer tests or repeats.",
        needed_usd=needed,
        left_usd=budget.left_usd,
    )


def _require_served(
    project_id: str, environment: str, function: Optional[str], probes: list
) -> None:
    served, _ = anyio.from_thread.run(connection_manager.served_names, project_id, environment)
    missing = [] if function in served else [repr(function)]
    if probes:
        served_probes = anyio.from_thread.run(
            connection_manager.served_probes, project_id, environment
        )
        missing += [f"probe {name}" for name in probes if name not in served_probes]
    if not missing:
        return
    raise _problem(
        409,
        DevRunError.NOT_CONNECTED,
        f"No agent process serves {', '.join(missing)} in environment {environment} right now.",
        "Start the agent, then call check_agent; run again once it says connected.",
    )


def _record_items(db: Session, session: DevSession, run_id: str, endpoint, test_set) -> None:
    common = {
        "dev_session_id": session.id,
        "organization_id": str(session.organization_id),
        "project_id": str(session.project_id),
    }
    connection = db.connection()
    dev_session_crud.record_items(
        connection,
        entities=[(EntityType.TEST_RUN.value, uuid.UUID(run_id))],
        role=SessionItemRole.CREATED,
        **common,
    )
    dev_session_crud.record_items(
        connection,
        entities=[(Endpoint.__name__, endpoint.id), (EntityType.TEST_SET.value, test_set.id)],
        role=SessionItemRole.USED,
        **common,
    )


def run_agent(
    db: Session, user: User, session: DevSession, request: RunAgentRequest
) -> Dict[str, Any]:
    """The estimate when ``dry_run``; else the started run, after the budget and connection
    checks."""
    if session.status != DevSessionStatus.ACTIVE.value:
        raise session_ended(session.status)
    project_id = str(session.project_id)
    environment = session_environment(session)
    agent = anyio.from_thread.run(read_agent, project_id, environment) or {}
    endpoint, test_set, estimate, sequential = plan_estimate(db, user, session, request, agent)
    if request.dry_run:
        return estimate.model_dump()
    _refuse_over_budget(db, session, estimate, request.max_cost_usd)
    function = function_name_of(endpoint)
    _require_served(project_id, environment, function, estimate.probes)

    code_version = upsert_code_version(
        db, agent.get("code"), str(session.organization_id), project_id
    )
    attributes = {
        REPEATS_KEY: request.repeats,
        DEV_RUN_KEY: dev_run_attributes(
            RunOrigin.LOCAL, session.id, code_version, estimate.cost_usd.high
        ),
    }
    if estimate.probes:
        attributes[PROBES_KEY] = estimate.probes
    if sequential:
        attributes[EXECUTION_MODE_KEY] = ExecutionMode.SEQUENTIAL.value
    started = execute_test_set_on_endpoint(
        db,
        str(test_set.id),
        endpoint.id,
        user,
        test_configuration_attributes=attributes,
        organization_id=str(session.organization_id),
        user_id=str(user.id),
        metrics=run_metric_entries(db, str(session.organization_id), request.metrics),
        tests_tagged=request.tests_tagged,
    )
    run_id = str(started["test_run_id"])
    _record_items(db, session, run_id, endpoint, test_set)
    db.commit()
    return RunStarted(
        test_run_id=run_id,
        task_id=str(started["task_id"]),
        status="queued",
        estimate=estimate,
        url=f"{session_url(session.id)}?run={run_id}",
    ).model_dump()
