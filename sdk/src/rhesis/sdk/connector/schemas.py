"""Pydantic schemas for connector messages."""

# NOTE: Counterpart at apps/backend/src/rhesis/backend/app/services/connector/schemas.py
# Keep in sync - these define the WebSocket wire protocol.

from enum import Enum
from typing import Any, Dict, List, Literal, Optional

from pydantic import BaseModel, Field, computed_field, model_validator

from rhesis.sdk.config import SDK_VERSION


class TestStatus(str, Enum):
    """Test execution status values."""

    SUCCESS = "success"
    ERROR = "error"


class FunctionParameter(BaseModel):
    """Function parameter schema."""

    name: str
    type: str
    default: Optional[str] = None


class FunctionMetadata(BaseModel):
    """Metadata about a collaborative function."""

    name: str
    parameters: Dict[str, Dict[str, Any]]
    return_type: str
    metadata: Dict[str, Any] = Field(default_factory=dict)


class RegisterMessage(BaseModel):
    """Message sent from SDK to backend to register functions and metrics.

    The backend binds the connection to the API key's project. ``project_id``
    is optional and, when sent, must match it.
    """

    type: str = "register"
    project_id: Optional[str] = None
    environment: Optional[str] = None
    sdk_version: str = SDK_VERSION
    functions: List[FunctionMetadata]
    metrics: List["MetricMetadata"] = Field(default_factory=list)
    probes: List["ProbeMetadata"] = Field(default_factory=list)
    # Ask the backend to acknowledge each result; older backends ignore this.
    result_ack: bool = True
    # The process's git state (rhesis.sdk.code_state); older backends ignore it.
    code: Optional[Dict[str, Any]] = None


# Field of the "registered" reply: each registered function's endpoint id, by function name.
# Left out when the backend couldn't read them; the SDK then keeps the ids it has.
REGISTERED_ENDPOINT_IDS = "endpoint_ids"

# Field of the "connected" message: the oldest SDK the platform registers.
CONNECTED_MIN_SDK_VERSION = "min_sdk_version"


class ExecuteTestMessage(BaseModel):
    """Message sent from backend to SDK to execute a test."""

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


class TestResultMessage(BaseModel):
    """Message sent from SDK to backend with test results."""

    type: str = "test_result"
    test_run_id: str
    status: TestStatus  # Validated enum: "success" or "error"
    output: Optional[Any] = None
    error: Optional[str] = None
    duration_ms: float
    trace_id: Optional[str] = None  # 32-char hex trace ID for linking to traces
    # The git state the test ran on, so a run notices code that changed under it.
    code: Optional[Dict[str, Any]] = None


class MetricMetadata(BaseModel):
    """Metadata about an SDK-registered metric."""

    name: str
    parameters: List[str] = Field(
        description="Parameter names this metric accepts (subset of the allowed set)"
    )
    return_type: str = "MetricResult"
    metadata: Dict[str, Any] = Field(default_factory=dict)


class ExecuteMetricMessage(BaseModel):
    """Message sent from backend to SDK to execute a metric."""

    type: str = "execute_metric"
    metric_run_id: str
    metric_name: str
    inputs: Dict[str, Any]


class MetricResultMessage(BaseModel):
    """Message sent from SDK to backend with metric evaluation results."""

    type: str = "metric_result"
    metric_run_id: str
    status: TestStatus
    score: Optional[Any] = None
    details: Dict[str, Any] = Field(default_factory=dict)
    error: Optional[str] = None
    duration_ms: float


class ProbeMetadata(BaseModel):
    """A registered probe: a function that reads state before and after each test."""

    name: str
    description: str = ""
    # Reads only the current test's state (by tag), so tests may run in parallel.
    partitioned: bool = False


class ExecuteProbeMessage(BaseModel):
    """Message sent from backend to SDK to read a probe's state."""

    type: str = "execute_probe"
    probe_run_id: str
    probe_name: str
    phase: str
    context: Dict[str, Any] = Field(default_factory=dict)


class ProbeResultMessage(BaseModel):
    """Message sent from SDK to backend with the state a probe read."""

    type: str = "probe_result"
    probe_run_id: str
    status: TestStatus
    state: Optional[Dict[str, Any]] = None
    error: Optional[str] = None
    duration_ms: float


class ResultAckMessage(BaseModel):
    """Sent by the backend once a result is handled for good."""

    type: str = "result_ack"
    test_run_id: Optional[str] = None
    metric_run_id: Optional[str] = None
    probe_run_id: Optional[str] = None


class PingMessage(BaseModel):
    """Ping message for keepalive."""

    type: str = "ping"


class PongMessage(BaseModel):
    """Pong response to ping."""

    type: str = "pong"


# Resolve forward references for RegisterMessage -> MetricMetadata, ProbeMetadata
RegisterMessage.model_rebuild()
