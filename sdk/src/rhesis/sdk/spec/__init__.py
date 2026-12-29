"""The shape of a test, shared by the SDK and the backend. See ``rhesis.sdk.spec.models``."""

from rhesis.sdk.spec.legacy import upgrade_spec
from rhesis.sdk.spec.models import (
    Expect,
    Message,
    MessageRole,
    MessageSource,
    ReplyExpect,
    Simulation,
    TestMetric,
    TestSpec,
    spec_problems,
)
from rhesis.sdk.spec.output import (
    EndpointFailure,
    ErrorKind,
    OutputMessage,
    RunError,
    SentFile,
    SimulationSummary,
    StopReason,
    TestOutput,
)

__all__ = [
    "EndpointFailure",
    "ErrorKind",
    "Expect",
    "Message",
    "MessageRole",
    "MessageSource",
    "OutputMessage",
    "ReplyExpect",
    "RunError",
    "SentFile",
    "Simulation",
    "SimulationSummary",
    "StopReason",
    "TestMetric",
    "TestOutput",
    "TestSpec",
    "spec_problems",
    "upgrade_spec",
]
