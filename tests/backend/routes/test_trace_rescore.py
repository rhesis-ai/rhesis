"""POST /telemetry/rescore: what a production re-score covers, and when it is refused."""

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from fastapi import status
from rhesis.telemetry.schemas import SpanKind, StatusCode

from rhesis.backend.app import models
from rhesis.backend.app.constants import AISpanAttributes, JobType
from rhesis.backend.app.crud.project import create_project
from rhesis.backend.app.crud.telemetry import create_trace_spans, move_spans_to_trace
from rhesis.backend.app.models.enums import JobStatus
from rhesis.backend.app.schemas.telemetry import OTELSpanCreate
from tests.backend.fixtures.rls import scope_to_project
from tests.backend.fixtures.rls import as_project

URL = "/telemetry/rescore"
LAUNCH = "rhesis.backend.jobs.launch_job"


def _root(trace_id, project_id, *, hours_ago=1, conversation_id=None, environment="production"):
    start = datetime.now(timezone.utc) - timedelta(hours=hours_ago)
    return OTELSpanCreate(
        trace_id=trace_id,
        span_id=uuid.uuid4().hex[:16],
        project_id=str(project_id),
        environment=environment,
        span_name="ai.endpoint.invoke",
        span_kind=SpanKind.SERVER,
        start_time=start,
        end_time=start + timedelta(seconds=1),
        status_code=StatusCode.OK,
        conversation_id=conversation_id,
        attributes={},
    )


def _trace(db, org_id, project_id, turns=1, **kwargs):
    trace_id = uuid.uuid4().hex
    conversation = str(uuid.uuid4()) if turns > 1 else None
    spans = [
        _root(trace_id, project_id, conversation_id=conversation, **kwargs) for _ in range(turns)
    ]
    create_trace_spans(db, spans, organization_id=org_id)
    return trace_id


def _moved_turn(db, org_id, project_id):
    """A conversation's trace id, and the one its second turn was sent with."""
    conversation, turn = (_trace(db, org_id, project_id) for _ in range(2))
    move_spans_to_trace(db, turn, conversation, "chat-1", AISpanAttributes.SOURCE_TRACE_ID)
    return conversation, turn


def _metric(db, org_id, user_id, name="Relevance", ground_truth_required=False):
    metric = models.Metric(
        name=name,
        ground_truth_required=ground_truth_required,
        class_name="NumericJudge",
        evaluation_prompt="p",
        score_type="numeric",
        organization_id=org_id,
        user_id=user_id,
    )
    db.add(metric)
    db.flush()
    return metric


@pytest.fixture
def project_metrics(test_db, test_org_id, authenticated_user_id, db_project):
    """Two trace metrics assigned to the project."""
    metrics = [
        _metric(test_db, test_org_id, authenticated_user_id, name) for name in ("Relevance", "Tone")
    ]
    db_project.attributes = {"trace_metrics": {"metric_ids": [str(m.id) for m in metrics]}}
    test_db.commit()
    return metrics


def _post(client, project, **body):
    return client.post(URL, json={"project_id": str(project.id), **body})


@pytest.mark.integration
class TestDryRun:
    def test_it_counts_traces_turns_conversations_and_metrics(
        self, authenticated_client, test_db, test_org_id, db_project, project_metrics
    ):
        _trace(test_db, test_org_id, db_project.id)
        _trace(test_db, test_org_id, db_project.id, turns=3)
        _trace(test_db, test_org_id, db_project.id, hours_ago=48)

        response = _post(
            authenticated_client,
            db_project,
            since=(datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
            dry_run=True,
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        body = response.json()
        assert (body["traces"], body["turns"], body["conversations"]) == (2, 4, 1)
        assert [m["name"] for m in body["metrics"]] == ["Relevance", "Tone"]
        assert body["job_id"] is None

    def test_newest_first_up_to_the_limit(
        self, authenticated_client, test_db, test_org_id, db_project, project_metrics
    ):
        _trace(test_db, test_org_id, db_project.id, hours_ago=3)
        newest = _trace(test_db, test_org_id, db_project.id, hours_ago=1)

        with patch(LAUNCH) as launch:
            response = _post(authenticated_client, db_project, limit=1)

        assert response.status_code == status.HTTP_200_OK, response.text
        assert launch.call_args.args[1] == [newest]

    def test_it_says_how_many_matched_beyond_the_limit(
        self, authenticated_client, test_db, test_org_id, db_project, project_metrics
    ):
        for hours_ago in (1, 2, 3):
            _trace(test_db, test_org_id, db_project.id, hours_ago=hours_ago)

        response = _post(authenticated_client, db_project, limit=2, dry_run=True)

        assert (response.json()["traces"], response.json()["matched"]) == (2, 3)

    def test_the_test_run_filter(
        self, authenticated_client, test_db, test_org_id, db_project, project_metrics
    ):
        _trace(test_db, test_org_id, db_project.id)

        response = _post(
            authenticated_client, db_project, test_run_id=str(uuid.uuid4()), dry_run=True
        )

        assert response.json()["traces"] == 0

    def test_the_environment_filter(
        self, authenticated_client, test_db, test_org_id, db_project, project_metrics
    ):
        _trace(test_db, test_org_id, db_project.id, environment="development")
        _trace(test_db, test_org_id, db_project.id)

        response = _post(authenticated_client, db_project, environment="production", dry_run=True)

        assert response.json()["traces"] == 1

    def test_chosen_metrics_only(self, authenticated_client, db_project, project_metrics):
        tone = project_metrics[1]

        response = _post(authenticated_client, db_project, metric_ids=[str(tone.id)], dry_run=True)

        assert [m["id"] for m in response.json()["metrics"]] == [str(tone.id)]

    def test_another_projects_trace_is_left_out(
        self,
        authenticated_client,
        test_db,
        test_org_id,
        authenticated_user_id,
        db_project,
        project_metrics,
    ):
        other = create_project(
            test_db,
            {"name": f"Other {uuid.uuid4()}", "description": "isolation"},
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        with as_project(test_db, other.id):
            conversation, turn = _moved_turn(test_db, test_org_id, other.id)

        response = _post(
            authenticated_client, db_project, trace_ids=[conversation, turn], dry_run=True
        )

        assert response.json()["traces"] == 0


@pytest.mark.integration
class TestStart:
    def test_it_queues_one_job(
        self, authenticated_client, test_db, test_org_id, db_project, project_metrics
    ):
        trace_id = _trace(test_db, test_org_id, db_project.id)

        with patch(LAUNCH) as launch:
            response = _post(authenticated_client, db_project, trace_ids=[trace_id])

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["task_id"] == launch.call_args.kwargs["celery_task_id"]
        task, trace_ids, metric_ids = launch.call_args.args
        assert task.name.endswith(JobType.TRACE_RESCORE.value)
        assert trace_ids == [trace_id]
        assert metric_ids == [str(m.id) for m in project_metrics]

    def test_a_moved_turns_own_id_covers_its_conversation_once(
        self, authenticated_client, test_db, test_org_id, db_project, project_metrics
    ):
        conversation, turn = _moved_turn(test_db, test_org_id, db_project.id)

        for trace_ids in ([turn], [turn, conversation, uuid.uuid4().hex]):
            with patch(LAUNCH) as launch:
                response = _post(authenticated_client, db_project, trace_ids=trace_ids)

            assert response.status_code == status.HTTP_200_OK, response.text
            body = response.json()
            assert (body["traces"], body["matched"], body["turns"]) == (1, 1, 2)
            assert launch.call_args.args[1] == [conversation]

    def test_a_trace_with_a_root_goes_by_its_id_whatever_moved_from_it(
        self, authenticated_client, test_db, test_org_id, db_project, project_metrics
    ):
        _, turn = _moved_turn(test_db, test_org_id, db_project.id)
        create_trace_spans(test_db, [_root(turn, db_project.id)], organization_id=test_org_id)

        with patch(LAUNCH) as launch:
            _post(authenticated_client, db_project, trace_ids=[turn])

        assert launch.call_args.args[1] == [turn]

    def test_a_dry_run_counts_against_neither_cap_nor_limit(
        self, authenticated_client, db_project, project_metrics
    ):
        with (
            patch("rhesis.backend.app.services.telemetry.rescore.enforce_job_capacity") as cap,
            patch("rhesis.backend.app.routers.telemetry.hit_post_parse_limit") as limit,
        ):
            response = _post(authenticated_client, db_project, dry_run=True)

        assert response.status_code == status.HTTP_200_OK, response.text
        cap.assert_not_called()
        limit.assert_not_called()

    def test_a_real_run_counts_against_both(
        self, authenticated_client, test_db, test_org_id, db_project, project_metrics
    ):
        trace_id = _trace(test_db, test_org_id, db_project.id)
        with (
            patch(LAUNCH),
            patch("rhesis.backend.app.services.telemetry.rescore.enforce_job_capacity") as cap,
            patch("rhesis.backend.app.routers.telemetry.hit_post_parse_limit") as limit,
        ):
            _post(authenticated_client, db_project, trace_ids=[trace_id])

        cap.assert_called_once()
        limit.assert_called_once()

    def test_the_permission_is_checked_in_the_body_project(
        self, authenticated_client, db_project, project_metrics
    ):
        with (
            patch(LAUNCH) as launch,
            patch(
                "rhesis.backend.app.routers.telemetry.authorize", return_value=False
            ) as authorize,
        ):
            response = _post(authenticated_client, db_project, dry_run=True)

        assert response.status_code == status.HTTP_403_FORBIDDEN
        assert authorize.call_args.kwargs["project_id"] == db_project.id
        launch.assert_not_called()

    def test_a_running_rescore_gives_409(
        self,
        authenticated_client,
        test_db,
        test_org_id,
        authenticated_user_id,
        db_project,
        project_metrics,
    ):
        trace_id = _trace(test_db, test_org_id, db_project.id)
        test_db.add(
            models.Job(
                job_type=JobType.TRACE_RESCORE.value,
                status=JobStatus.RUNNING.value,
                started_at=datetime.now(timezone.utc),
                organization_id=test_org_id,
                user_id=authenticated_user_id,
                project_id=db_project.id,
            )
        )
        test_db.commit()

        with patch(LAUNCH) as launch:
            response = _post(authenticated_client, db_project, trace_ids=[trace_id])

        assert response.status_code == status.HTTP_409_CONFLICT
        launch.assert_not_called()

    def test_a_dry_run_names_the_rescore_already_running(
        self,
        authenticated_client,
        test_db,
        test_org_id,
        authenticated_user_id,
        db_project,
        project_metrics,
    ):
        """So a drawer reopened mid-job can show that job instead of offering a second."""
        job = models.Job(
            job_type=JobType.TRACE_RESCORE.value,
            status=JobStatus.RUNNING.value,
            started_at=datetime.now(timezone.utc),
            organization_id=test_org_id,
            user_id=authenticated_user_id,
            project_id=db_project.id,
        )
        test_db.add(job)
        test_db.commit()

        response = _post(authenticated_client, db_project, dry_run=True)

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["running_job_id"] == str(job.id)

    def test_a_dry_run_with_nothing_running_names_no_job(
        self, authenticated_client, db_project, project_metrics
    ):
        response = _post(authenticated_client, db_project, dry_run=True)

        assert response.json()["running_job_id"] is None

    def test_no_matching_trace_is_refused(self, authenticated_client, db_project, project_metrics):
        with patch(LAUNCH) as launch:
            response = _post(authenticated_client, db_project, trace_ids=[uuid.uuid4().hex])

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        launch.assert_not_called()


@pytest.mark.integration
class TestAnyMetric:
    def test_a_metric_the_project_doesnt_judge_traces_with_is_allowed(
        self,
        authenticated_client,
        test_db,
        test_org_id,
        authenticated_user_id,
        db_project,
        project_metrics,
    ):
        """Any of the organization's metrics may be asked for, assigned or not."""
        stray = _metric(test_db, test_org_id, authenticated_user_id, "Stray")
        test_db.commit()

        response = _post(authenticated_client, db_project, metric_ids=[str(stray.id)], dry_run=True)

        assert response.status_code == status.HTTP_200_OK, response.text
        assert [m["name"] for m in response.json()["metrics"]] == ["Stray"]

    def test_a_metric_needing_a_reference_answer_is_warned_about(
        self,
        authenticated_client,
        test_db,
        test_org_id,
        authenticated_user_id,
        db_project,
        project_metrics,
    ):
        """A trace carries no expected response, so such a metric would judge against an
        empty one. The dry run says so; it does not refuse the choice."""
        strict = _metric(
            test_db, test_org_id, authenticated_user_id, "Exactness", ground_truth_required=True
        )
        test_db.commit()

        response = _post(
            authenticated_client, db_project, metric_ids=[str(strict.id)], dry_run=True
        )

        assert response.status_code == status.HTTP_200_OK, response.text
        assert [m["name"] for m in response.json()["metrics"]] == ["Exactness"]
        assert "Exactness needs an expected response" in " ".join(response.json()["warnings"])

    def test_the_ordinary_metrics_carry_no_warning(
        self, authenticated_client, db_project, project_metrics
    ):
        response = _post(authenticated_client, db_project, dry_run=True)

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["warnings"] == []

    def test_a_metric_of_another_organization_is_not_found(
        self, authenticated_client, db_project, project_metrics
    ):
        response = _post(
            authenticated_client,
            db_project,
            metric_ids=[str(uuid.uuid4())],
            dry_run=True,
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "Metrics not found" in response.json()["detail"]

    def test_a_metric_held_by_another_project_is_not_found(
        self,
        authenticated_client,
        test_db,
        test_org_id,
        authenticated_user_id,
        db_project,
        project_metrics,
    ):
        """The choice is what the project can see, which is its own metrics and the
        organization's unscoped ones, not another project's."""
        other = models.Project(
            name=f"Other Project {uuid.uuid4().hex[:8]}",
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        test_db.add(other)
        test_db.flush()
        # RLS refuses another project's row under this project's scope, so write it
        # from that project's own scope and come back.
        scope_to_project(test_db, other.id)
        elsewhere = _metric(test_db, test_org_id, authenticated_user_id, "Elsewhere")
        elsewhere.project_id = other.id
        test_db.flush()
        scope_to_project(test_db, db_project.id)
        test_db.commit()

        response = _post(
            authenticated_client, db_project, metric_ids=[str(elsewhere.id)], dry_run=True
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT, response.text
        assert "Metrics not found" in response.json()["detail"]

    def test_a_project_with_no_trace_metrics_of_its_own_still_counts_its_traces(
        self, authenticated_client, test_db, test_org_id, db_project
    ):
        """So the drawer can show the traces and offer a metric to add, rather than refuse
        a project that has never judged traces the one feature that would let it start."""
        _trace(test_db, test_org_id, db_project.id)

        response = _post(authenticated_client, db_project, dry_run=True)

        assert response.status_code == status.HTTP_200_OK, response.text
        assert response.json()["traces"] == 1
        assert response.json()["metrics"] == []

    def test_such_a_project_re_scores_with_a_metric_it_is_given(
        self, authenticated_client, test_db, test_org_id, authenticated_user_id, db_project
    ):
        _trace(test_db, test_org_id, db_project.id)
        stray = _metric(test_db, test_org_id, authenticated_user_id, "Stray")
        test_db.commit()

        response = _post(authenticated_client, db_project, metric_ids=[str(stray.id)], dry_run=True)

        assert response.status_code == status.HTTP_200_OK, response.text
        assert [m["name"] for m in response.json()["metrics"]] == ["Stray"]


@pytest.mark.integration
class TestRefused:
    def test_starting_with_no_metric_to_judge_with(
        self, authenticated_client, test_db, test_org_id, db_project
    ):
        """The dry run counts the traces; only the start needs a metric."""
        trace_id = _trace(test_db, test_org_id, db_project.id)

        response = _post(authenticated_client, db_project, trace_ids=[trace_id])

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert "Choose the metrics" in response.json()["detail"]

    def test_trace_ids_and_filters_together(self, authenticated_client, db_project):
        response = _post(
            authenticated_client, db_project, trace_ids=["a"], environment="production"
        )

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    def test_more_than_500_traces(self, authenticated_client, db_project):
        response = _post(authenticated_client, db_project, limit=501)

        assert response.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT

    def test_a_project_the_caller_cannot_enter(self, authenticated_client):
        response = authenticated_client.post(
            URL, json={"project_id": str(uuid.uuid4()), "dry_run": True}
        )

        assert response.status_code == status.HTTP_403_FORBIDDEN
