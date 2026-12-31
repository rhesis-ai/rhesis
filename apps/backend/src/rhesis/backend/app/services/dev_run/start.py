"""``rhesis run``: run a test set on the developer's local agent (contract 7.1).

The run is tagged cli, or local when it is a development run, carries the code the agent
reported, and repeats each test inside one run. With no test set or function named, it takes this
branch's own: the test set its work created after its last run, else the one that run used,
and the only function this checkout serves.
"""

from __future__ import annotations

import uuid
from typing import Any, Dict, Optional

import anyio
from sqlalchemy.orm import Session

from rhesis.backend.app.constants import (
    DevRunError,
    DevWorkStatus,
    EntityType,
    ExecutionMode,
    RunOrigin,
    WorkItemRole,
)
from rhesis.backend.app.crud import dev_work as dev_work_crud
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.crud.endpoint import sdk_endpoints_by_function
from rhesis.backend.app.models.dev_work import DevWork
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.models.test_set import TestSet
from rhesis.backend.app.models.user import User
from rhesis.backend.app.schemas.dev_run import RunAgentRequest, RunStarted, RunTestSet
from rhesis.backend.app.services.connector.manager import connection_manager
from rhesis.backend.app.services.dev_run import noise
from rhesis.backend.app.services.dev_run.check import function_name_of
from rhesis.backend.app.services.dev_run.code_version import read_agent, upsert_code_version
from rhesis.backend.app.services.dev_run.effects import PROBES_KEY
from rhesis.backend.app.services.dev_run.holdout import is_held_out, shown_holdout
from rhesis.backend.app.services.dev_run.origin import DEV_RUN_KEY, dev_run_attributes
from rhesis.backend.app.services.dev_run.summary import test_run_url
from rhesis.backend.app.services.dev_work.errors import DevWorkProblem, work_ended
from rhesis.backend.app.services.dev_work.repo import work_environment
from rhesis.backend.app.services.run_metrics import run_metric_entries
from rhesis.backend.app.services.test_set import (
    REPEATS_KEY,
    count_test_set_tests,
    execute_test_set_on_endpoint,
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


def _problem(status: int, code: DevRunError, message: str, fix: str, **extra) -> DevWorkProblem:
    return DevWorkProblem(status, code, message, fix, extra=extra or None)


def resolve_endpoint(db: Session, work: DevWork, request: RunAgentRequest) -> Endpoint:
    """The function named, or the only function this checkout serves."""
    environment = work_environment(work)
    endpoints = sdk_endpoints_by_function(db, str(work.project_id), environment)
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
    elsewhere = _environments_serving(db, work, request.function, environment)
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


def _environments_serving(
    db: Session, work: DevWork, function: Optional[str], environment: str
) -> list:
    """Other local environments where the function is registered, to explain a miss."""
    rows = db.query(Endpoint).filter(
        Endpoint.project_id == work.project_id, Endpoint.environment != environment
    )
    return sorted(
        {
            e.environment
            for e in rows
            if is_local_environment(e.environment) and function_name_of(e) == function
        }
    )


def branch_test_set(db: Session, work: DevWork) -> Optional[TestSet]:
    """The test set this branch's work created or used after its last run, else the one that
    run used."""
    ran, ran_at = dev_work_crud.last_run_test_set(db, work.id)
    sets = dev_work_crud.items_by_recency(db, work.id, EntityType.TEST_SET.value)
    for set_id, recorded_at in sets:
        if ran is not None and recorded_at <= ran_at:
            break
        found = db.get(TestSet, set_id)
        if found is not None and found.deleted_at is None:
            return found
    return ran


def _test_set_needed(db: Session, work: DevWork) -> DevWorkProblem:
    recent = (
        db.query(TestSet)
        .filter(TestSet.project_id == work.project_id, TestSet.deleted_at.is_(None))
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
        "Write one in .rhesis/test-sets/<name>.yaml, or run again with --test-set <id>.",
    )


def _resolve_tests(db: Session, work: DevWork, request: RunAgentRequest) -> tuple[TestSet, int]:
    """The test set to run, and how many of its tests the run takes."""
    if request.test_set_id is None:
        test_set = branch_test_set(db, work)
        if test_set is None:
            raise _test_set_needed(db, work)
    else:
        test_set = test_set_crud.resolve_test_set(
            request.test_set_id, db, organization_id=str(work.organization_id)
        )
    if test_set is None:
        raise _problem(
            404,
            DevRunError.TEST_SET_NOT_FOUND,
            "No test set with this id.",
            "Find its id with list_test_sets.",
        )
    tests = count_test_set_tests(
        db,
        test_set.id,
        request.tests_tagged,
        test_ids=request.versions.tests if request.versions else None,
    )
    if tests == 0:
        raise _problem(
            422,
            DevRunError.NO_TESTS,
            f"Test set {test_set.name!r} has no tests to run"
            + (f" tagged {', '.join(request.tests_tagged)}." if request.tests_tagged else "."),
            "Its tests are kept in a file, which holds no tags: run it without tags."
            if test_set.key
            else "Add tests with add_tests_bulk, or drop tests_tagged.",
        )
    return test_set, tests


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
    """Whether the run goes one test at a time, and the sentence saying why."""
    shared = [p["name"] for p in probes if not p.get("partitioned")]
    if shared:
        return True, f"sequential, because probe {', '.join(shared)} is not partitioned"
    return False, f"parallel, up to {DEFAULT_BATCH_CONCURRENCY} conversations at a time"


def _count_held_out(db: Session, test_set: TestSet, request: RunAgentRequest) -> int:
    versions = request.versions
    share = versions.holdout if versions else shown_holdout(test_set)
    if not share:
        return 0
    keys = test_set_crud.get_set_test_keys(
        db, test_set.id, request.tests_tagged, versions.tests if versions else None
    )
    return sum(is_held_out(key, share) for key in keys)


def too_few_tests_note(tests: int, held_out: int = 0, repeats: int = 1) -> Optional[str]:
    """Said before the run, since a comparison of two such runs can show little or nothing."""
    seen = tests - held_out
    if seen < noise.MIN_TESTS:
        besides = f" besides the {held_out} held out" if held_out else ""
        shows = (
            "only show a big change, and only for these tests"
            if noise.can_show_a_change(seen, repeats)
            else "never show a change"
        )
        return (
            f"With {seen} tests{besides}, comparing this run with another can {shows}. Add tests "
            f"until there are at least {noise.MIN_TESTS} before the baseline run."
        )
    if 0 < held_out < noise.MIN_TESTS and not noise.can_show_a_change(held_out, repeats):
        return (
            f"Only {held_out} of the {tests} tests are held out, too few for a verdict on them: "
            f"it takes {noise.MIN_TESTS}. Add tests or raise the holdout."
        )
    return None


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


def _record_items(db: Session, work: DevWork, run_id: str, endpoint, test_set) -> None:
    common = {
        "dev_work_id": work.id,
        "organization_id": str(work.organization_id),
        "project_id": str(work.project_id),
    }
    connection = db.connection()
    dev_work_crud.record_items(
        connection,
        entities=[(EntityType.TEST_RUN.value, uuid.UUID(run_id))],
        role=WorkItemRole.CREATED,
        **common,
    )
    dev_work_crud.record_items(
        connection,
        entities=[(Endpoint.__name__, endpoint.id), (EntityType.TEST_SET.value, test_set.id)],
        role=WorkItemRole.USED,
        **common,
    )


def run_agent(db: Session, user: User, work: DevWork, request: RunAgentRequest) -> Dict[str, Any]:
    """The started run, once the agent is connected."""
    if work.status != DevWorkStatus.ACTIVE.value:
        raise work_ended(work.status)
    project_id = str(work.project_id)
    environment = work_environment(work)
    agent = anyio.from_thread.run(read_agent, project_id, environment) or {}
    endpoint = resolve_endpoint(db, work, request)
    test_set, tests = _resolve_tests(db, work, request)
    chosen = choose_probes(agent, request.probes)
    probes = [p["name"] for p in chosen]
    sequential, execution = execution_text(chosen)
    _require_served(project_id, environment, function_name_of(endpoint), probes)

    code_version = upsert_code_version(db, agent.get("code"), str(work.organization_id), project_id)
    attributes = {
        REPEATS_KEY: request.repeats,
        DEV_RUN_KEY: dev_run_attributes(
            work.id, code_version, RunOrigin.LOCAL if request.dev else RunOrigin.CLI
        ),
    }
    if probes:
        attributes[PROBES_KEY] = probes
    if sequential:
        attributes[EXECUTION_MODE_KEY] = ExecutionMode.SEQUENTIAL.value
    started = execute_test_set_on_endpoint(
        db,
        str(test_set.id),
        endpoint.id,
        user,
        test_configuration_attributes=attributes,
        organization_id=str(work.organization_id),
        user_id=str(user.id),
        metrics=run_metric_entries(db, str(work.organization_id), request.metrics),
        tests_tagged=request.tests_tagged,
        versions=request.versions.model_dump(mode="json", exclude_none=True)
        if request.versions
        else None,
    )
    run_id = str(started["test_run_id"])
    held_out = _count_held_out(db, test_set, request)
    _record_items(db, work, run_id, endpoint, test_set)
    db.commit()
    return RunStarted(
        test_run_id=run_id,
        task_id=str(started["task_id"]),
        status="queued",
        test_set=RunTestSet(id=str(test_set.id), name=test_set.name),
        tests=tests,
        held_out=held_out,
        probes=probes,
        execution=execution,
        note=too_few_tests_note(tests, held_out, request.repeats),
        url=test_run_url(run_id),
    ).model_dump()
