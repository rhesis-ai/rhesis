from rhesis.sdk.clients import CONNECTOR_DISABLED, DisabledClient, RhesisClient
from rhesis.sdk.config import SDK_VERSION, api_key, base_url, project_id
from rhesis.sdk.context import EndpointContext
from rhesis.sdk.current_test import CurrentTest, current_test
from rhesis.sdk.decorators import (
    ObserverBuilder,
    bind_context,
    collaborate,
    create_observer,
    endpoint,
    metric,
    observe,
    probe,
)
from rhesis.sdk.decorators._state import (
    get_experiment_parameters,
    get_parameters,
    get_test_parameters,
)
from rhesis.sdk.enums import ExecutionMode, TestType
from rhesis.sdk.errors import RhesisAPIError
from rhesis.sdk.parameters import Parameters
from rhesis.sdk.probes import ProbeContext, ProbePhase
from rhesis.sdk.telemetry.tracer import end_conversation

__version__ = SDK_VERSION

# Make these variables available at the module level
__all__ = [
    "api_key",
    "base_url",
    "project_id",
    "__version__",
    "ExecutionMode",
    "TestType",
    "RhesisAPIError",
    "RhesisClient",
    "DisabledClient",
    "CONNECTOR_DISABLED",
    "endpoint",
    "end_conversation",
    "collaborate",  # Backwards compatibility
    "metric",
    "probe",
    "ProbeContext",
    "ProbePhase",
    "observe",
    "create_observer",
    "ObserverBuilder",
    "bind_context",
    "get_experiment_parameters",
    "get_parameters",
    "get_test_parameters",
    "Parameters",
    "EndpointContext",
    "CurrentTest",
    "current_test",
]
