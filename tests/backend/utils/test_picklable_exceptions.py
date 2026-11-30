"""Exceptions raised inside Celery jobs reach the result backend as themselves.

Celery pickles a job's exception; one whose ``__init__`` takes more than the message
used to come back as ``UnpickleableExceptionWrapper`` and lose its type.
"""

import pickle

import pytest
from celery.utils.serialization import UnpickleableExceptionWrapper, get_pickleable_exception

from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.quota.enforcement import QuotaExceededError, QuotaVerdict
from rhesis.backend.app.quota.hosted_refusals import (
    HostedRequestTooLarge,
    HostedThroughputExceeded,
)
from rhesis.backend.app.services.job_capacity import JobCapacityExceededError
from rhesis.backend.app.services.telemetry.admission import IngestRejected, Rejection
from rhesis.backend.app.utils.database_exceptions import (
    ItemDeletedException,
    ItemNotFoundException,
)
from rhesis.backend.app.utils.foreign_refs import ForeignReferenceError
from rhesis.backend.app.utils.model_errors import (
    ModelConfigurationError,
    ModelNotConfiguredError,
)

_VERDICT = QuotaVerdict(
    resource=QuotaResource.MODEL_TOKENS,
    used=120,
    limit=100,
    allowed=False,
    over_limit=True,
    kind="flow",
    period_end=None,
)


@pytest.mark.parametrize(
    "exc",
    [
        QuotaExceededError(_VERDICT),
        HostedRequestTooLarge(50_000, 32_000),
        HostedThroughputExceeded(org_level=True),
        HostedThroughputExceeded(org_level=False),
        ModelNotConfiguredError("generation", ModelConfigurationError("bad key")),
        ItemDeletedException("Metric", "abc", item_name="Faithfulness"),
        ItemNotFoundException("Metric", "abc"),
        ForeignReferenceError("project_id"),
        JobCapacityExceededError(10),
        IngestRejected(Rejection(status_code=429, message="Slow down", retry_after=5)),
    ],
    ids=lambda e: type(e).__name__,
)
def test_job_exceptions_survive_pickling(exc):
    assert not isinstance(get_pickleable_exception(exc), UnpickleableExceptionWrapper)

    copy = pickle.loads(pickle.dumps(exc))

    assert type(copy) is type(exc)
    assert str(copy) == str(exc)
    assert copy.args == exc.args
