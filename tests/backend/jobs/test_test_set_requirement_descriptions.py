"""The generation job passes the requirement descriptions it was given to the synthesizer.

The router reads them under the test set's project and puts them in the job's config.
The job hands the backend's own ``GenerationConfig`` to the SDK synthesizers, so these
tests also render the real SDK prompt from what the job passed, for both kinds of test.
"""

from unittest.mock import MagicMock, Mock, patch

import pytest

from rhesis.backend.jobs.test_set import generate_and_save_test_set
from rhesis.sdk.models.base import BaseLLM
from rhesis.sdk.synthesizers import ConfigSynthesizer, Content

NAME = "R3: Escalates genuine red flags immediately"
CRITERIA = "Chest pain with arm numbness gets the fixed escalation reply."


def _fake_db_test_set():
    row = MagicMock()
    row.id = "ts-1"
    row.name = "Test Set"
    row.attributes = {"metadata": {}}
    return row


def _config_passed_to_synthesizer(content: Content):
    synthesizer = MagicMock()
    synthesizer.generate.return_value.tests = []

    with (
        patch.object(
            generate_and_save_test_set,
            "get_tenant_context",
            return_value=("org-1", "user-1", "proj-1"),
        ),
        patch.object(generate_and_save_test_set, "update_state"),
        patch.object(generate_and_save_test_set, "emit"),
        patch.object(generate_and_save_test_set, "set_progress"),
        patch("rhesis.backend.jobs.test_set._resolve_generation_model", return_value="m"),
        patch("rhesis.sdk.synthesizers.ConfigSynthesizer", return_value=synthesizer) as synth_cls,
        patch(
            "rhesis.backend.jobs.test_set._save_to_new_test_set",
            return_value=_fake_db_test_set(),
        ),
        patch("rhesis.backend.app.services.usage.dispatch_accrual"),
    ):
        generate_and_save_test_set(
            config={
                "generation_prompt": "Test a visit-prep agent",
                "requirements": [NAME],
                "requirement_descriptions": {NAME: CRITERIA},
            },
            num_tests=1,
            content=content.value,
        )

    assert synth_cls.call_args.kwargs["content"] == content
    return synth_cls.call_args.kwargs["config"]


def _prompt(content: Content, config) -> str:
    model = Mock(spec=BaseLLM)
    model.generate.return_value = {"tests": []}
    synth = ConfigSynthesizer(config=config, model=model, content=content)
    synth._generate_batch(1, content, **synth._get_template_context())
    call = model.generate.call_args
    return call.args[0] if call.args else call.kwargs["prompt"]


@pytest.mark.unit
@pytest.mark.parametrize("content", [Content.QUESTIONS, Content.CONVERSATIONS])
def test_descriptions_reach_the_generation_prompt(content):
    config = _config_passed_to_synthesizer(content)

    assert config.requirement_descriptions == {NAME: CRITERIA}
    assert CRITERIA in _prompt(content, config)
