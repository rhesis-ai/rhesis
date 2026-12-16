"""``rhesis run``: run a test set on the developer's local agent (contract 7.1).

The run is tagged local, carries the code the agent reported, and repeats each test inside
one run. With no test set or function named, it takes this branch's own: the test set its
work last ran or created, and the only function this checkout serves.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, Optional

import anyio
from sqlalchemy import select
from sqlalchemy.orm import Session

from rhesis.backend.app.constants import (
    DevRunError,
    DevSessionStatus,
    EntityType,
    ExecutionMode,
    SessionItemRole,
)
from rhesis.backend.app.crud import dev_session as dev_session_crud
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.crud.endpoint import sdk_endpoints_by_function
from rhesis.backend.app.models.dev_session import DevSession, DevSessionItem
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.models.test import Test, test_test_set_association
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.test_set import TestSet, test_set_metric_association
from rhesis.backend.app.models.user import User
from rhesis.backend.app.schemas.dev_run import RunAgentRequest, RunEstimate, RunStarted
from rhesis.backend.app.services.connector.manager import connection_manager
from rhesis.backend.app.services.dev_run.check import function_name_of
from rhesis.backend.app.services.dev_run.code_version import read_agent, upsert_code_version
from rhesis.backend.app.services.dev_run.effects import PROBES_KEY
from rhesis.backend.app.services.dev_run.estimate import RunShape, estimate_run
from rhesis.backend.app.services.dev_run.origin import DEV_RUN_KEY, dev_run_attributes
from rhesis.backend.app.services.dev_run.summary import test_run_url
from rhesis.backend.app.services.dev_session.errors import DevSessionProblem, session_ended
from rhesis.backend.app.services.dev_session.repo import session_environment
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
#: How many candidates an "which one?" error lists.
_CHOICES = 5
_FIX_CONNECT = (
    "Add @endpoint to the agent's entry function, then start it with `rhesis serve "
    "<module:function>` in this checkout, which registers it in {environment}."
)


def _problem(status: int, code: DevRunError, message: str, fix: str, **extra) -> DevSessionProblem:
    return DevSessionProblem(status, code, message, fix, extra=extra or None)


def resolve_endpoint(db: Session, session: DevSession, request: RunAgentRequest) -> Endpoint:
    """The endpoint named by id, the function named, or the only function this checkout
    serves."""
    if request.endpoint_id:
        return _endpoint_by_id(db, session, request.endpoint_id)
    environment = session_environment(session)
    endpoints = sdk_endpoints_by_function(db, str(session.project_id), environment)
    if request.function is None:
        if len(endpoints) == 1:
            return next(iter(endpoints.values()))
        if endpoints:
            raise _problem(
                409,
                DevRunError.FUNCTION_NEEDED,
                f"This checkout serves {len(endpoints)} functions: "
                f"{', '.join(sorted(endpoints)[:_CHOICES])}.",
                "Run again with --function <name>.",
                functions=sorted(endpoints),
            )
    if request.function in endpoints:
        return endpoints[request.function]
    known = sorted(endpoints)
    listed = f" Registered: {', '.join(known)}." if known else ""
    elsewhere = _environments_serving(db, session, request.function, environment)
    if elsewhere:
        listed += (
            f" It is registered in {', '.join(elsewhere)}: another checkout, or an agent "
            "process that did not load this checkout's RHESIS_ENVIRONMENT."
        )
    named = f"function {request.function!r}" if request.function else "function"
    raise _problem(
        404,
        DevRunError.FUNCTION_NOT_FOUND,
        f"No {named} has registered in environment {environment}.{listed}",
        _FIX_CONNECT.format(environment=environment),
    )


def _endpoint_by_id(db: Session, session: DevSession, endpoint_id: str) -> Endpoint:
    try:
        found = db.get(Endpoint, uuid.UUID(endpoint_id))
    except ValueError:
        found = None
    if found is None or found.project_id != session.project_id:
        raise _problem(
            404,
            DevRunError.ENDPOINT_NOT_FOUND,
            "No endpoint with this id in this repository's project.",
            "Pass function instead: the name of the @endpoint function.",
        )
    return found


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


def _items(db: Session, session: DevSession, entity_type: str) -> list:
    """Ids of what this branch's work holds of a type, newest first."""
    return list(
        db.scalars(
            select(DevSessionItem.entity_id)
            .where(
                DevSessionItem.dev_session_id == session.id,
                DevSessionItem.entity_type == entity_type,
                DevSessionItem.deleted_at.is_(None),
            )
            .order_by(DevSessionItem.created_at.desc())
        )
    )


def branch_test_set(db: Session, session: DevSession) -> Optional[TestSet]:
    """The test set this branch's work last ran, else the one it last created or used."""
    for run_id in _items(db, session, EntityType.TEST_RUN.value):
        run = db.get(TestRun, run_id)
        configuration = run.test_configuration if run is not None else None
        if configuration is not None and configuration.test_set_id is not None:
            found = db.get(TestSet, configuration.test_set_id)
            if found is not None and found.deleted_at is None:
                return found
    for set_id in _items(db, session, EntityType.TEST_SET.value):
        found = db.get(TestSet, set_id)
        if found is not None and found.deleted_at is None:
            return found
    return None


def _test_set_needed(db: Session, session: DevSession) -> DevSessionProblem:
    recent = (
        db.query(TestSet)
        .filter(TestSet.project_id == session.project_id, TestSet.deleted_at.is_(None))
        .order_by(TestSet.created_at.desc())
        .limit(_CHOICES)
        .all()
    )
    listed = "; ".join(f"{t.name} ({t.id})" for t in recent)
    return _problem(
        409,
        DevRunError.TEST_SET_NEEDED,
        "This branch has no test set of its own yet."
        + (f" The project's newest: {listed}." if listed else ""),
        "Create one with create_test_set_bulk, or run again with --test-set <id>.",
    )


def _resolve_tests(
    db: Session, session: DevSession, request: RunAgentRequest
) -> tuple[TestSet, list]:
    if request.test_set_id is None:
        test_set = branch_test_set(db, session)
        if test_set is None:
            raise _test_set_needed(db, session)
    else:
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
            "Decorate the function with @probe in the agent (rhesis serve restarts it), or "
            "leave probes out to read every registered probe.",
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
    estimate = estimate_run(db, user, session, endpoint, shape, execution)
    estimate.probes = [p["name"] for p in probes]
    return endpoint, test_set, estimate, sequential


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
        "Start the agent with `rhesis serve <module:function>`, then run again.",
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
    """The started run, with its estimate, once the agent is connected."""
    if session.status != DevSessionStatus.ACTIVE.value:
        raise session_ended(session.status)
    if request.title and request.title != session.title:
        session.title = request.title
    project_id = str(session.project_id)
    environment = session_environment(session)
    agent = anyio.from_thread.run(read_agent, project_id, environment) or {}
    endpoint, test_set, estimate, sequential = plan_estimate(db, user, session, request, agent)
    function = function_name_of(endpoint)
    _require_served(project_id, environment, function, estimate.probes)

    code_version = upsert_code_version(
        db, agent.get("code"), str(session.organization_id), project_id
    )
    attributes = {
        REPEATS_KEY: request.repeats,
        DEV_RUN_KEY: dev_run_attributes(session.id, code_version),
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
        url=test_run_url(run_id),
    ).model_dump()
