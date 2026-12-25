"""Celery's failure and revoke signals move the test run, under real row-level security.

The handlers open their own session, so the rows are really committed: ``test_db`` sets
the organization on its connection and would hide a lookup that forgot to.
"""

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import patch

import pytest
from celery.worker import state as worker_state
from celery.worker.request import Request
from kombu import Connection

from rhesis.backend.app.crud.test_run import get_test_run
from rhesis.backend.app.database import get_db_with_tenant_variables
from rhesis.backend.app.error_handlers import public_message
from rhesis.backend.app.models.endpoint import Endpoint
from rhesis.backend.app.models.project import Project
from rhesis.backend.app.models.test_configuration import TestConfiguration
from rhesis.backend.app.models.test_run import TestRun
from rhesis.backend.app.models.test_set import TestSet
from rhesis.backend.celery.core import app
from rhesis.backend.celery.signals import (
    _EXECUTE_TEST_CONFIGURATION_TASK,
    handle_task_failure,
)
from rhesis.backend.jobs.enums import RunStatus
from rhesis.backend.jobs.execution.result_processor import (
    update_test_run_status as record_results,
)
from rhesis.backend.jobs.execution.run import update_test_run_status
from rhesis.backend.jobs.test_configuration import execute_test_configuration
from tests.backend.fixtures.rls import scope_session_to_org, scope_session_to_project
from tests.backend.fixtures.test_setup import create_test_organization_and_user


@pytest.fixture
def queued_run(real_commit_test_db):
    db = real_commit_test_db
    tag = uuid.uuid4().hex[:8]
    org, user, _ = create_test_organization_and_user(
        db, f"Signals {tag}", f"signals-{tag}@rhesis-test.com", "Signals User"
    )
    db.info["_owned_org_ids"].append(str(org.id))
    org_id, user_id = str(org.id), str(user.id)
    scope_session_to_org(db, org_id)
    project = db.query(Project).filter(Project.organization_id == org_id).first()
    project_id = str(project.id)
    scope_session_to_project(db, project_id)
    endpoint = Endpoint(
        name="e", connection_type="REST", organization_id=org_id, project_id=project_id
    )
    test_set = TestSet(name="s", organization_id=org_id, project_id=project_id)
    db.add_all([endpoint, test_set])
    db.flush()
    config = TestConfiguration(
        endpoint_id=endpoint.id,
        test_set_id=test_set.id,
        organization_id=org_id,
        user_id=user_id,
        project_id=project_id,
    )
    db.add(config)
    db.flush()
    task_id = str(uuid.uuid4())
    run = TestRun(
        test_configuration_id=config.id,
        organization_id=org_id,
        user_id=user_id,
        project_id=project_id,
        attributes={"task_id": task_id, "status": RunStatus.QUEUED.value},
    )
    db.add(run)
    db.commit()
    return SimpleNamespace(
        id=run.id,
        config_id=str(config.id),
        task_id=task_id,
        headers={"organization_id": org_id, "user_id": user_id, "project_id": project_id},
        stored=lambda: _stored(db, run),
    )


def _stored(db, run):
    """The run's status and attributes as the database holds them."""
    db.expire_all()
    db.refresh(run)
    return run.status.name if run.status else None, run.attributes


def _revoke(run, kwargs):
    """Queue the job as ``launch_job`` does and let Celery's own request revoke it."""
    with Connection("memory://") as connection:
        queue = connection.SimpleQueue(f"revoke-{run.task_id}")
        execute_test_configuration.apply_async(
            args=["config"],
            kwargs=kwargs,
            task_id=run.task_id,
            headers=dict(run.headers),
            producer=connection.Producer(),
            queue=queue.queue,
        )
        request = Request(
            queue.get(timeout=5),
            app=app,
            task=execute_test_configuration,
            on_ack=lambda *_, **__: None,
            on_reject=lambda *_, **__: None,
        )
    worker_state.revoked.add(run.task_id)
    try:
        assert request.revoked()
    finally:
        worker_state.revoked.discard(run.task_id)


@pytest.mark.integration
@pytest.mark.parametrize("by_run_id", [True, False])
def test_a_revoked_job_cancels_its_run(queued_run, by_run_id):
    _revoke(queued_run, {"test_run_id": str(queued_run.id)} if by_run_id else {})

    status, attributes = queued_run.stored()
    assert status == attributes["status"] == RunStatus.CANCELLED.value
    assert "completed_at" in attributes


def _fail(run, message):
    handle_task_failure(
        sender=SimpleNamespace(
            name=_EXECUTE_TEST_CONFIGURATION_TASK,
            request=SimpleNamespace(headers=run.headers),
        ),
        task_id=run.task_id,
        exception=RuntimeError(message),
        kwargs={"test_run_id": str(run.id)},
    )


def _set_status(run, status, error=None):
    with get_db_with_tenant_variables(**run.headers) as db:
        row = get_test_run(db, run.id, organization_id=run.headers["organization_id"])
        update_test_run_status(db, row, status.value, error)


@pytest.mark.integration
def test_a_failed_job_fails_its_run(queued_run):
    _fail(queued_run, "worker lost")

    status, attributes = queued_run.stored()
    assert status == attributes["status"] == RunStatus.FAILED.value
    assert attributes["error"] == public_message(500)


@pytest.mark.integration
def test_a_cancelled_run_is_not_relabelled_failed(queued_run):
    _revoke(queued_run, {"test_run_id": str(queued_run.id)})

    _fail(queued_run, "torn down mid-cancel")

    status, attributes = queued_run.stored()
    assert status == attributes["status"] == RunStatus.CANCELLED.value


@pytest.mark.integration
def test_a_run_cancelled_while_running_stays_cancelled_when_its_job_fails(queued_run):
    def cancelled_then_broken(*_, **__):
        _set_status(queued_run, RunStatus.CANCELLED)
        raise RuntimeError("torn down mid-cancel")

    with patch(
        "rhesis.backend.jobs.test_configuration.execute_test_cases",
        side_effect=cancelled_then_broken,
    ) as execute:
        execute_test_configuration.apply(
            args=[queued_run.config_id],
            kwargs={"test_run_id": str(queued_run.id)},
            task_id=queued_run.task_id,
            headers=dict(queued_run.headers),
            retries=execute_test_configuration.max_retries,
        )

    execute.assert_called_once()
    status, attributes = queued_run.stored()
    assert status == attributes["status"] == RunStatus.CANCELLED.value
    assert "error" not in attributes


@pytest.mark.integration
def test_cancelling_between_retries_cancels_the_run(queued_run):
    _set_status(queued_run, RunStatus.FAILED, "first attempt")

    _revoke(queued_run, {"test_run_id": str(queued_run.id)})

    status, attributes = queued_run.stored()
    assert status == attributes["status"] == RunStatus.CANCELLED.value
    assert "error" not in attributes


@pytest.mark.integration
def test_deleting_a_queued_run_logs_no_error(queued_run, caplog):
    with get_db_with_tenant_variables(**queued_run.headers) as db:
        org_id = queued_run.headers["organization_id"]
        get_test_run(db, queued_run.id, organization_id=org_id).soft_delete()

    _revoke(queued_run, {"test_run_id": str(queued_run.id)})

    assert "Failed to update test run status" not in caplog.text


@pytest.mark.integration
def test_a_retry_drops_the_failed_attempts_error(queued_run):
    _set_status(queued_run, RunStatus.FAILED, "first attempt")
    _set_status(queued_run, RunStatus.PROGRESS)

    status, attributes = queued_run.stored()
    assert status == attributes["status"] == RunStatus.PROGRESS.value
    assert not {"error", "completed_at"} & attributes.keys()


@pytest.mark.integration
def test_a_run_that_finishes_after_a_failed_attempt_has_no_error(queued_run):
    _set_status(queued_run, RunStatus.FAILED, "first attempt")

    with get_db_with_tenant_variables(**queued_run.headers) as db:
        run = get_test_run(db, queued_run.id, organization_id=queued_run.headers["organization_id"])
        record_results(
            db,
            run,
            RunStatus.COMPLETED.value,
            datetime.now(timezone.utc),
            None,
            lambda *_, **__: None,
        )

    status, attributes = queued_run.stored()
    assert status == attributes["status"] == RunStatus.COMPLETED.value
    assert "error" not in attributes
