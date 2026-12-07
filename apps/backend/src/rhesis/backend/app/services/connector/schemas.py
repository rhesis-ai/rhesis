"""Pydantic schemas for connector service."""

# NOTE: Counterpart at sdk/src/rhesis/sdk/connector/schemas.py
# Keep in sync - these define the WebSocket wire protocol.

import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import TYPE_CHECKING, Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, computed_field, model_validator

if TYPE_CHECKING:
    from rhesis.backend.app.auth.principal import Principal


class ConnectorMessageType(str, Enum):
    """``type`` of the messages an SDK sends the backend."""

    REGISTER = "register"
    TEST_RESULT = "test_result"
    METRIC_RESULT = "metric_result"
    PROBE_RESULT = "probe_result"
    PONG = "pong"


@dataclass(frozen=True)
class WebSocketConnectionContext:
    """Immutable context for an authenticated WebSocket connection.

    Created at connection time from the authenticated user. The organization_id
    and user_id cannot be overridden by subsequent messages — they are derived
    solely from the authentication token.

    token_project_id: the project stored on the API token. It is the project
    the connector registers for; a token without one cannot register.
    """

    connection_id: str = field(default_factory=lambda: uuid.uuid4().hex)
    user_id: str = ""
    organization_id: str = ""
    token_project_id: Optional[str] = None
    # Who authenticated, with the token's scopes; register checks its permission.
    principal: Optional["Principal"] = None


class FunctionMetadata(BaseModel):
    """Metadata about a collaborative function."""

    name: str
    parameters: Dict[str, Dict[str, Any]]
    return_type: str
    metadata: Dict[str, Any] = Field(default_factory=dict)


class MetricMetadata(BaseModel):
    """Metadata about an SDK-registered metric."""

    name: str
    parameters: List[str] = Field(default_factory=list)
    return_type: str = "MetricResult"
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ProbeMetadata(BaseModel):
    """A probe the SDK registered: it reads state before and after each test."""

    name: str = Field(..., max_length=128)
    description: str = Field("", max_length=500)
    # Reads only the current test's state, so a run may keep its tests parallel.
    partitioned: bool = False


class RegisterMessage(BaseModel):
    """Message received from SDK to register functions and metrics.

    ``project_id`` is optional: the connection binds to its API key's project,
    and a value here must match it.
    """

    type: str = "register"
    project_id: Optional[str] = None
    environment: Optional[str] = None
    sdk_version: str
    functions: List[FunctionMetadata]
    metrics: List[MetricMetadata] = Field(default_factory=list)
    probes: List[ProbeMetadata] = Field(default_factory=list)
    # The SDK keeps each result until acknowledged. Released SDKs warn on unknown
    # message types, so only connections that ask for acks get them.
    result_ack: bool = False
    # The agent's git state (sdk code_state.py); never file contents.
    code: Optional[Dict[str, Any]] = None


# Field of the "registered" reply: each registered function's endpoint id, by function name.
REGISTERED_ENDPOINT_IDS = "endpoint_ids"


class ExecuteTestMessage(BaseModel):
    """Message sent to SDK to execute a test."""

    type: str = "execute_test"
    test_run_id: str
    function_name: str
    inputs: Dict[str, Any]
    parameters: Dict[str, Any] = Field(default_factory=dict)
    parameter_version: Optional[str] = None
    parameter_experiment_id: Optional[str] = None
    parameter_source: Optional[Literal["environment", "experiment_id", "version"]] = None
    parameter_source_environment: Optional[str] = None
    parameter_schema: Optional[Dict[str, Any]] = None
    test_parameters: Dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="before")
    @classmethod
    def _normalize_wire_fields(cls, data: Any) -> Any:
        if not isinstance(data, dict):
            return data
        # Accept ``experiment_parameters`` as the preferred wire name,
        # falling back to ``parameters`` for backward compatibility.
        if "experiment_parameters" in data and "parameters" not in data:
            data = {**data, "parameters": data["experiment_parameters"]}
        if "parameter_source_environment" not in data and "parameter_source_label" in data:
            data = {
                **data,
                "parameter_source_environment": data.get("parameter_source_label"),
            }
        if data.get("parameter_source") == "label":
            data = {**data, "parameter_source": "environment"}
        return data

    @computed_field  # type: ignore[prop-decorator]
    @property
    def experiment_parameters(self) -> Dict[str, Any]:
        """Alias for ``parameters`` (the preferred name since 0.16)."""
        return self.parameters


class ExecuteMetricMessage(BaseModel):
    """Message sent to SDK to execute a metric."""

    type: str = "execute_metric"
    metric_run_id: str
    metric_name: str
    inputs: Dict[str, Any]


class ExecuteProbeMessage(BaseModel):
    """Message sent to SDK to read one probe's state for one test."""

    type: str = "execute_probe"
    probe_run_id: str
    probe_name: str
    phase: str
    context: Dict[str, Any] = Field(default_factory=dict)


class ProbeResultMessage(BaseModel):
    """Message received from SDK with the state a probe read."""

    type: str = "probe_result"
    probe_run_id: str
    status: str  # "success" or "error"
    state: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    duration_ms: float = 0.0


class TestResultMessage(BaseModel):
    """Message received from SDK with test results."""

    type: str = "test_result"
    test_run_id: str
    status: str  # "success" or "error"
    output: Optional[Any] = None
    error: Optional[str] = None
    trace_id: Optional[str] = None
    duration_ms: float
    # The agent's git state when the test ran.
    code: Optional[Dict[str, Any]] = None


class MetricResultMessage(BaseModel):
    """Message received from SDK with metric evaluation results."""

    type: str = "metric_result"
    metric_run_id: str
    status: str  # "success" or "error"
    score: Optional[Any] = None
    details: Dict[str, Any] = Field(default_factory=dict)
    error: Optional[str] = None
    duration_ms: float


class ResultAckMessage(BaseModel):
    """Sent to the SDK once a result is handled for good: accepted, or ignored as late.

    A result rejected only because this connection may not answer it yet gets no
    ack, so the SDK sends it again after registering.
    """

    type: str = "result_ack"
    test_run_id: Optional[str] = None
    metric_run_id: Optional[str] = None
    probe_run_id: Optional[str] = None


class EnvironmentConnectionStatus(BaseModel):
    """Whether an SDK is connected in one environment, and the functions it serves."""

    environment: str
    connected: bool
    functions: List[str] = Field(default_factory=list)


class ConnectionStatus(BaseModel):
    """Connection status for a project, per environment."""

    project_id: str
    connected: bool
    environments: List[EnvironmentConnectionStatus]
