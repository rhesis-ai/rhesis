"""
Tests for the timestamps the test run read endpoints return.

The Test Runs grid shows a "Created" column from ``created_at``, which the
TestRun response schema used to leave out (along with ``updated_at``), so
every run showed "N/A".
"""

from fastapi import status
from fastapi.testclient import TestClient

from rhesis.backend.app.models.dev_work import DevWork
from rhesis.backend.app.models.test_run import TestRun


def _assert_timestamps(row: dict, test_run: TestRun):
    assert row["created_at"] == test_run.created_at.isoformat()
    assert row["updated_at"] == test_run.updated_at.isoformat()


class TestTestRunTimestamps:
    """``created_at`` and ``updated_at`` are returned by the detail and list endpoints."""

    def test_detail_returns_timestamps(
        self, authenticated_client: TestClient, db_test_run: TestRun
    ):
        response = authenticated_client.get(f"/test_runs/{db_test_run.id}")

        assert response.status_code == status.HTTP_200_OK
        _assert_timestamps(response.json(), db_test_run)

    def test_list_returns_timestamps(self, authenticated_client: TestClient, db_test_run: TestRun):
        response = authenticated_client.get("/test_runs/")

        assert response.status_code == status.HTTP_200_OK
        listed = {row["id"]: row for row in response.json()}
        _assert_timestamps(listed[str(db_test_run.id)], db_test_run)


def test_a_development_run_says_so_and_names_its_branch(
    authenticated_client: TestClient, db_test_run: TestRun, test_db
):
    path = f"/test_runs/{db_test_run.id}"
    platform = authenticated_client.get(path).json()
    assert (platform["origin"], platform["dev_work"]) == ("platform", None)

    work = DevWork(
        organization_id=db_test_run.organization_id,
        project_id=db_test_run.project_id,
        user_id=db_test_run.user_id,
        branch="feat/refunds",
        repo={"name": "agent"},
    )
    test_db.add(work)
    test_db.flush()
    db_test_run.origin, db_test_run.dev_work_id = "local", work.id
    test_db.commit()

    listed = authenticated_client.get("/test_runs/", params={"$filter": "origin eq 'local'"})
    for row in (authenticated_client.get(path).json(), *listed.json()):
        assert row["id"] == str(db_test_run.id)
        assert (row["origin"], row["dev_work"]["branch"]) == ("local", "feat/refunds")
    assert listed.headers["X-Total-Count"] == "1"
