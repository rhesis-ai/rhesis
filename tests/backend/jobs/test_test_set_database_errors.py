"""A database error in a generation job is stored and raised with a general message."""

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.exc import OperationalError

from rhesis.backend.app.error_handlers import public_message
from rhesis.backend.jobs import test_set as jobs

DATABASE_ERROR = OperationalError("INSERT INTO test_set (name)", {"name": "secret"}, Exception("x"))


def _run(task, **kwargs):
    with (
        patch.object(task, "get_tenant_context", return_value=("org", "user", "project")),
        patch.object(task, "update_state"),
        patch.object(jobs, "_resolve_generation_model", return_value="model"),
        patch.object(jobs, "_generate_within_limit", return_value=MagicMock(tests=[])),
        patch("rhesis.sdk.synthesizers.ConfigSynthesizer"),
        patch("rhesis.sdk.synthesizers.OWASPSynthesizer"),
        patch.object(jobs, "_attach_tests_to_existing_test_set", side_effect=DATABASE_ERROR),
        patch.object(jobs, "_save_test_set_to_database", side_effect=DATABASE_ERROR),
        pytest.raises(Exception) as raised,
    ):
        task.run(num_tests=1, **kwargs)
    return str(raised.value)


@pytest.mark.unit
class TestDatabaseErrorsInGenerationJobs:
    def test_the_stored_reason_and_the_raised_error_are_general(self):
        with patch.object(jobs, "_mark_test_set_generation_failed") as mark_failed:
            raised = _run(
                jobs.generate_and_save_test_set,
                config={"requirements": ["Refunds"]},
                test_type="Single-Turn",
                test_set_id="ts-1",
            )

        assert mark_failed.call_args.args[-1] == public_message(500)
        assert raised.endswith(public_message(500))

    def test_the_owasp_job_raises_a_general_message(self):
        raised = _run(
            jobs.generate_and_save_owasp_test_set,
            framework="llm",
            purpose="Support",
            categories=["llm01"],
        )

        assert raised.endswith(public_message(500))
