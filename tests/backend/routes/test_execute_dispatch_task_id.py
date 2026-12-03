"""
Starting a run must dispatch under the same Celery id it stores on the test run.

Cancelling a queued test run works by revoking the id held in
``test_run.attributes["task_id"]``. If the run is dispatched under a different
id, the revoke targets nothing and a queued run cannot be cancelled -- with no
error anywhere, because both halves succeed on their own.

That is exactly what a wrong keyword produces: ``launch_job`` takes
``celery_task_id``, and anything else lands in ``**kwargs`` and is forwarded to
the task as an argument, while ``launch_job`` quietly mints an id of its own.
"""

from unittest.mock import MagicMock, patch
from uuid import uuid4

import pytest


@pytest.mark.unit
class TestExecuteDispatchTaskId:
    def test_dispatches_under_the_id_stored_on_the_test_run(self):
        from rhesis.backend.app.services.test_run_launch import start_run

        user = MagicMock(id=str(uuid4()), organization_id=str(uuid4()))

        test_run = MagicMock()
        test_run.id = uuid4()

        captured = {}

        def fake_create_test_run(db, draft, task_id=None, metric_plan=None, attributes=None):
            captured["stored_id"] = task_id
            captured["metric_plan"] = metric_plan
            return test_run

        with (
            patch("rhesis.backend.jobs.execution.run.draft_run", return_value=MagicMock()),
            patch(
                "rhesis.backend.jobs.execution.run.create_test_run",
                side_effect=fake_create_test_run,
            ),
            # The model check; it returns the metric plan the run is created with.
            patch(
                "rhesis.backend.jobs.execution.run.plan_run_for_user",
                return_value={"metric_backends": ["sdk"]},
            ),
            patch("rhesis.backend.jobs.launch_job") as mock_launch,
        ):
            mock_launch.return_value = MagicMock(id="ignored")

            start_run(
                MagicMock(),
                user,
                check_quota=False,
                test_set=MagicMock(),
                endpoint_id=uuid4(),
                run_config={},
            )

        # The keyword matters: `task_id=` would be swallowed by **kwargs and
        # forwarded to the task instead of setting Celery's dispatch id.
        assert "celery_task_id" in mock_launch.call_args.kwargs, (
            "launch_job must receive celery_task_id; a different keyword is "
            "forwarded to the task as an argument and the dispatch id is lost"
        )
        assert "task_id" not in mock_launch.call_args.kwargs

        assert mock_launch.call_args.kwargs["celery_task_id"] == captured["stored_id"], (
            "the id stored on the test run must be the id dispatched under, "
            "or revoking it cannot cancel the queued run"
        )

        # The plan the models were checked against is the one stored on the run.
        assert captured["metric_plan"] == {"metric_backends": ["sdk"]}
