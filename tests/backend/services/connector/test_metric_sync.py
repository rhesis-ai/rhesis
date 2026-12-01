"""SDK metric sync: what declared parameters say, and which project a sync touches."""

import uuid
from types import SimpleNamespace

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.services.connector.handlers.metric_sync import (
    _update_existing_metric,
    sync_sdk_metrics,
)
from tests.backend.fixtures.rls import as_project


def _synced(parameters):
    metric = SimpleNamespace(
        name="m",
        description="",
        score_type="numeric",
        evaluation_examples=None,
        ground_truth_required=None,
        context_required=None,
    )
    _update_existing_metric(metric, {"parameters": parameters}, {})
    return metric


def test_declaring_expectations_marks_the_metric_as_needing_a_reference():
    assert _synced(["output", "expectations"]).ground_truth_required is True
    assert _synced(["input", "output"]).ground_truth_required is False


def test_context_is_never_required_since_it_comes_from_the_trace():
    assert _synced(["output", "trace"]).context_required is False


def _project(db, org_id, user_id):
    project = models.Project(
        name=f"SDK metrics {uuid.uuid4().hex[:8]}", organization_id=org_id, user_id=user_id
    )
    db.add(project)
    db.flush()
    return str(project.id)


def _sync(db, org_id, user_id, project_id, *names, still_served=frozenset()):
    with as_project(db, project_id):
        stats = sync_sdk_metrics(
            db=db,
            metrics_data=[{"name": n, "parameters": ["input", "output"]} for n in names],
            organization_id=org_id,
            user_id=user_id,
            project_id=project_id,
            still_served=still_served,
        )
    assert stats["errors"] == []
    return stats


def _statuses(db, project_id):
    with as_project(db, project_id):
        rows = (
            db.query(models.Metric.name, models.Status.name)
            .join(models.Status, models.Metric.status_id == models.Status.id)
            .filter(
                models.Metric.project_id == project_id,
                models.Metric.evaluation_examples.like('%"sdk_connection"%'),
            )
            .all()
        )
        return dict(rows)


@pytest.mark.integration
class TestSyncPerProject:
    def test_connectors_in_two_projects_keep_each_others_metrics_active(
        self, test_db, test_org_id, authenticated_user_id
    ):
        a = _project(test_db, test_org_id, authenticated_user_id)
        b = _project(test_db, test_org_id, authenticated_user_id)

        _sync(test_db, test_org_id, authenticated_user_id, a, "shared", "only_a")
        stats = _sync(test_db, test_org_id, authenticated_user_id, b, "shared", "only_b")
        _sync(test_db, test_org_id, authenticated_user_id, a, "shared", "only_a")

        assert stats == {"created": 2, "updated": 0, "marked_inactive": 0, "errors": []}
        assert _statuses(test_db, a) == {"shared": "Active", "only_a": "Active"}
        assert _statuses(test_db, b) == {"shared": "Active", "only_b": "Active"}

    def test_a_removed_metric_goes_inactive_in_its_project_only(
        self, test_db, test_org_id, authenticated_user_id
    ):
        a = _project(test_db, test_org_id, authenticated_user_id)
        b = _project(test_db, test_org_id, authenticated_user_id)
        _sync(test_db, test_org_id, authenticated_user_id, a, "keep", "drop")
        _sync(test_db, test_org_id, authenticated_user_id, b, "keep", "drop")

        stats = _sync(test_db, test_org_id, authenticated_user_id, a, "keep")

        assert stats["marked_inactive"] == 1
        assert _statuses(test_db, a) == {"keep": "Active", "drop": "Inactive"}
        assert _statuses(test_db, b) == {"keep": "Active", "drop": "Active"}

    def test_another_apps_metric_in_the_project_stays_active(
        self, test_db, test_org_id, authenticated_user_id
    ):
        a = _project(test_db, test_org_id, authenticated_user_id)
        _sync(test_db, test_org_id, authenticated_user_id, a, "travel_tone")

        stats = _sync(
            test_db,
            test_org_id,
            authenticated_user_id,
            a,
            "research_tone",
            still_served={"travel_tone", "research_tone"},
        )

        assert stats["marked_inactive"] == 0
        assert _statuses(test_db, a) == {"travel_tone": "Active", "research_tone": "Active"}

    def test_a_project_less_sdk_metric_is_left_alone(
        self, test_db, test_org_id, authenticated_user_id
    ):
        """An org-wide row from the old metrics-only path is not a project's to sync."""
        a = _project(test_db, test_org_id, authenticated_user_id)
        old = _project(test_db, test_org_id, authenticated_user_id)
        _sync(test_db, test_org_id, authenticated_user_id, old, "legacy", "other")
        with as_project(test_db, old):
            # Leave the rows project-less, as the old metrics-only path wrote them.
            for metric in test_db.query(models.Metric).filter(models.Metric.project_id == old):
                metric.project_id = None
            test_db.flush()

        stats = _sync(test_db, test_org_id, authenticated_user_id, a, "legacy")

        assert stats["created"] == 1
        assert stats["marked_inactive"] == 0
        assert _statuses(test_db, None) == {"legacy": "Active", "other": "Active"}
        assert _statuses(test_db, a) == {"legacy": "Active"}
