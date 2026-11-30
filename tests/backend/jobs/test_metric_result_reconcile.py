"""The hourly reconcile job binds each tenant scope itself, as the app role.

``metric_result`` forces RLS, and the job's connection (``engine.connect()``) has no request
scope. ``iter_tenant_scopes`` binds ``app.current_organization`` and ``app.current_project``
before each scope, and re-binds after each scope's commit; this runs the real job against
really committed rows to show it.
"""

import json
from uuid import uuid4

import pytest
from sqlalchemy import text

from rhesis.backend.app.database import engine
from rhesis.backend.jobs.metric_results import reconcile_metric_results
from tests.backend.fixtures.database import AdminSessionLocal

METRICS = {"metrics": {"Refunds": {"is_successful": False, "spans": [{"span_id": "a" * 16}]}}}


@pytest.fixture
def committed_results():
    """Two projects of a fresh org, each with a stored test result that has no rows yet."""
    admin = AdminSessionLocal()
    org = uuid4()
    projects, results = [uuid4(), uuid4()], []
    admin.execute(
        text("INSERT INTO organization (id, name) VALUES (:o, :n)"),
        {"o": org, "n": f"reconcile-{org}"},
    )
    for project in projects:
        admin.execute(
            text("INSERT INTO project (id, name, organization_id) VALUES (:p, 'p', :o)"),
            {"p": project, "o": org},
        )
        result = uuid4()
        admin.execute(
            text(
                "INSERT INTO test_result (id, organization_id, project_id, test_metrics)"
                " VALUES (:r, :o, :p, CAST(:m AS jsonb))"
            ),
            {"r": result, "o": org, "p": project, "m": json.dumps(METRICS)},
        )
        results.append(result)
    admin.commit()
    try:
        yield results
    finally:
        for table in ("metric_result", "test_result", "project"):
            admin.execute(text(f"DELETE FROM {table} WHERE organization_id = :o"), {"o": org})
        admin.execute(text("DELETE FROM organization WHERE id = :o"), {"o": org})
        admin.commit()
        admin.close()


@pytest.mark.integration
def test_the_job_writes_rows_in_every_project_as_the_app_role(committed_results):
    with engine.connect() as connection:
        bypasses = connection.execute(
            text("SELECT rolsuper OR rolbypassrls FROM pg_roles WHERE rolname = current_user")
        ).scalar()
    assert bypasses is False

    reconcile_metric_results.run()

    admin = AdminSessionLocal()
    try:
        counts = [
            admin.execute(
                text("SELECT count(*) FROM metric_result WHERE test_result_id = :r"), {"r": r}
            ).scalar()
            for r in committed_results
        ]
    finally:
        admin.close()
    assert counts == [2, 2]
