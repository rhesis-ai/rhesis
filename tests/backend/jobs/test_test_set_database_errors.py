"""What a failed generation job stores and raises never includes the raw error text."""

from unittest.mock import MagicMock, patch

import pytest
from sqlalchemy.exc import OperationalError

from rhesis.backend.app.error_handlers import public_message
from rhesis.backend.app.utils.model_errors import describe_model_error
from rhesis.backend.jobs import test_set as jobs
from rhesis.sdk.synthesizers.base import TestGenerationError

DATABASE_ERROR = OperationalError("INSERT INTO test_set (name)", {"name": "secret"}, Exception("x"))


def _run(task, error=DATABASE_ERROR, **kwargs):
    with (
        patch.object(task, "get_tenant_context", return_value=("org", "user", "project")),
        patch.object(task, "update_state"),
        patch.object(jobs, "_resolve_generation_model", return_value="model"),
        patch.object(jobs, "_generate_within_limit", return_value=MagicMock(tests=[])),
        patch("rhesis.sdk.synthesizers.ConfigSynthesizer"),
        patch("rhesis.sdk.synthesizers.OWASPSynthesizer"),
        patch.object(jobs, "_attach_tests_to_existing_test_set", side_effect=error),
        patch.object(jobs, "_save_test_set_to_database", side_effect=error),
        pytest.raises(Exception) as raised,
    ):
        task.run(num_tests=1, **kwargs)
    return str(raised.value)


class ProviderError(Exception):
    status_code = 401


def _synthesizer_error():
    try:
        raise TestGenerationError("Incorrect API key secret") from ProviderError("secret")
    except ValueError as e:
        return e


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

    def test_a_provider_error_is_described_without_its_text(self):
        with patch.object(jobs, "_mark_test_set_generation_failed") as mark_failed:
            raised = _run(
                jobs.generate_and_save_test_set,
                error=_synthesizer_error(),
                config={"requirements": ["Refunds"]},
                test_type="Single-Turn",
                test_set_id="ts-1",
            )

        described = describe_model_error(ProviderError())
        assert mark_failed.call_args.args[-1] == described
        assert raised == f"Test set generation failed: {described}"

    def test_the_owasp_job_describes_a_provider_error(self):
        raised = _run(
            jobs.generate_and_save_owasp_test_set,
            error=ProviderError("secret"),
            framework="llm",
            purpose="Support",
            categories=["llm01"],
        )

        assert raised.endswith(describe_model_error(ProviderError()))

    @pytest.mark.parametrize(
        "error,expected",
        [
            (jobs.GeneratedTestsUnsavable("None could be saved."), "None could be saved."),
            (TestGenerationError("Try later.", reason="Try later."), "Try later."),
        ],
    )
    def test_our_own_reasons_are_kept_by_both_jobs(self, error, expected):
        kwargs = {"config": {"requirements": ["Refunds"]}, "test_type": "Single-Turn"}
        assert _run(jobs.generate_and_save_test_set, error=error, **kwargs).endswith(expected)
        kwargs = {"framework": "llm", "purpose": "Support", "categories": ["llm01"]}
        assert _run(jobs.generate_and_save_owasp_test_set, error=error, **kwargs).endswith(expected)
