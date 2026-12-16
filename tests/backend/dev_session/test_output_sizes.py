"""The work context stays small enough to read on every turn (contract 14): measured with
o200k_base, the tokenizer of the GPT models Codex and Cursor run."""

import uuid

import pytest

from rhesis.backend.app.schemas.dev_session import WorkContext
from rhesis.backend.app.services.instance_readiness import no_model_problem

pytestmark = pytest.mark.unit


def test_the_work_context_is_small(count):
    context = WorkContext(
        project={"id": uuid.uuid4(), "name": "support-agent", "created": True},
        branch="fix/refunds-retry-once-on-timeout",
        title="Customers get refunded twice when the payment provider is slow",
        environment="local-ab12cd34",
        instance={"kind": "local", "model_ready": False, "problems": [no_model_problem()]},
    )

    assert count(context.model_dump(mode="json")) < 300
