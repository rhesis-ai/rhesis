"""
Output providers for test execution.

Provides different strategies for obtaining test output:
- LiveOutput: the test's conversation with its endpoint, Penelope included when it simulates
- TestResultOutput: Cached output from a previous TestResult (re-scoring)
- TraceOutput: Output extracted from stored OpenTelemetry traces

All providers return a TestOutput dataclass, enabling the runner to evaluate
metrics uniformly regardless of how the output was obtained.
"""

import logging
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Dict, NamedTuple, Optional
from uuid import UUID

from rhesis.backend.app.crud import test_result as test_result_crud
from rhesis.backend.app.crud.telemetry import get_trace_by_id
from rhesis.backend.app.services.run_config import run_parameters

logger = logging.getLogger(__name__)


def _load_run_params(db, test_execution_context: Optional[Dict[str, Any]]) -> Dict[str, Any]:
    """Load resolved parameter snapshot from the TestRun attributes.

    Returns an empty dict when no parameters are available, so callers
    can always do ``if params: input_data["params"] = params``.
    """
    if not test_execution_context:
        return {}
    test_run_id = test_execution_context.get("test_run_id")
    if not test_run_id:
        return {}
    try:
        from rhesis.backend.app.models.test_run import TestRun

        run = db.query(TestRun).filter(TestRun.id == UUID(test_run_id)).first()
        if run:
            return run_parameters(run)
    except Exception as e:
        logger.warning("Failed to load run parameters for %s: %s", test_run_id, e)
    return {}


@dataclass
class TestOutput:
    """Output from a test, regardless of how it was obtained."""

    response: Dict[str, Any]  # Endpoint response or conversation summary
    execution_time: float = 0.0  # ms; 0 for stored outputs
    metrics: Dict[str, Any] = field(default_factory=dict)  # Pre-evaluated (Penelope)
    source: str = "live"  # "live" | "test_result" | "trace"
    # False when the run produced nothing to judge (see conversation.Conversation).
    scoreable: bool = True


class OutputProvider(ABC):
    """Gets test output from some source."""

    @abstractmethod
    async def get_output(self, **kwargs) -> TestOutput:
        """Obtain test output from the provider's source.

        Each provider accepts keyword arguments relevant to its source.
        Common kwargs include: db, endpoint_id, organization_id, user_id,
        test_id, prompt_content, test_execution_context, test.

        Returns:
            TestOutput containing the response and metadata.
        """
        ...


class ContractResolution(NamedTuple):
    contract: Optional[Dict[str, Any]]
    usable: bool
    # Why the contract can't be used, worded for the user; empty when it can.
    reason: str = ""


def unusable_contract_error(reason: str) -> str:
    """The error a test that can't be scored reports instead of running."""
    return f"The test was not run because it could not be scored. {reason}".strip()


def resolve_contract(db, test, user_id: Optional[str], model: Any = None) -> ContractResolution:
    """The evaluation contract a simulated test runs with, interpreted on first use.

    ``ensure_contract`` sets it on the test without committing: the request or Celery task
    scope around every caller commits it, and a commit here could land ahead of that scope's
    other pending writes. ``model`` is the run's evaluation model; without one the user's
    default is resolved.

    ``usable`` is False only when an interpretation came back too unsure to score: the test
    then reports Error, never a verdict nobody should trust. A test that doesn't simulate has
    nothing to interpret and is ``(None, True)``.
    """
    from rhesis.backend.app.schemas.evaluation_contract import authored_fields
    from rhesis.backend.app.services.test_interpretation import (
        contract_usability,
        ensure_contract,
    )

    if authored_fields(test) is None:
        return ContractResolution(None, True)

    evaluation_contract = ensure_contract(db, test, user_id=user_id, model=model)
    usable, reason = contract_usability(evaluation_contract)
    if not usable:
        logger.warning("Test %s has no usable evaluation contract: %s", test.id, reason)
        return ContractResolution(None, False, reason)
    return ContractResolution(evaluation_contract.model_dump(mode="json", exclude_none=True), True)


class LiveOutput(OutputProvider):
    """Live output: the test's conversation with its endpoint (see conversation.py)."""

    def __init__(self, model=None, evaluation_model=None, invoke_attempts: Optional[int] = None):
        """``model`` is Penelope's; ``invoke_attempts`` defaults to a run's, pass 1 when a
        client waits on the answer."""
        from rhesis.backend.jobs.execution.batch.context import DEFAULT_INVOKE_MAX_ATTEMPTS

        self.model = model
        self.evaluation_model = evaluation_model
        self.invoke_attempts = invoke_attempts or DEFAULT_INVOKE_MAX_ATTEMPTS

    async def get_output(
        self,
        *,
        db,
        test,
        endpoint_id,
        organization_id,
        user_id,
        test_execution_context=None,
        params=None,
        **kwargs,
    ) -> TestOutput:
        from rhesis.backend.app.crud.endpoint import get_endpoint
        from rhesis.backend.app.services.invokers.tracing import persist_deferred_trace
        from rhesis.backend.jobs.execution.conversation import run_conversation
        from rhesis.backend.jobs.execution.executors.data import load_test_files
        from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget

        start_time = datetime.now(timezone.utc)
        endpoint = get_endpoint(db, UUID(str(endpoint_id)), organization_id, None)
        if endpoint is None:
            raise ValueError(f"Endpoint {endpoint_id} not found or not accessible")

        target = BackendEndpointTarget(
            endpoint=endpoint,
            organization_id=organization_id,
            user_id=user_id,
            project_id=str(endpoint.project_id) if endpoint.project_id else None,
            test_execution_context=test_execution_context,
            invoke_max_attempts=self.invoke_attempts,
            params=params if params is not None else _load_run_params(db, test_execution_context),
            test_parameters=test.test_parameters,
        )

        async def _resolve_contract() -> ContractResolution:
            return resolve_contract(db, test, user_id, self.evaluation_model)

        conversation = await run_conversation(
            test,
            target,
            load_test_files(db, test.id) if test.id else [],
            self._penelope_agent() if test.simulate else None,
            _resolve_contract,
        )
        for trace in target.deferred_traces:
            persist_deferred_trace(db, trace)
        return TestOutput(
            response=conversation.output,
            execution_time=(datetime.now(timezone.utc) - start_time).total_seconds() * 1000,
            metrics=conversation.penelope_metrics,
            scoreable=conversation.scoreable,
        )

    def _penelope_agent(self) -> Any:
        if not self.model:
            return None
        from rhesis.backend.app.utils.usage_tracking import stamp_usage_provenance
        from rhesis.backend.app.utils.user_model_utils import ensure_language_model
        from rhesis.penelope import PenelopeAgent

        # See the fuller note in batch/runner.py.
        agent = PenelopeAgent(model=ensure_language_model(self.model))
        stamp_usage_provenance(agent.model, metered=True)
        return agent


class TestResultOutput(OutputProvider):
    """Stored output from a previous TestResult -- works for any test type.

    Uses test_result_crud.get_test_results() with OData filter for multi-tenant safe lookup.
    """

    def __init__(self, reference_test_run_id: str):
        # Validate UUID format to prevent malformed filter strings
        UUID(reference_test_run_id)
        self.reference_test_run_id = reference_test_run_id

    async def get_output(
        self,
        *,
        db,
        test_id,
        organization_id=None,
        user_id=None,
        **kwargs,
    ) -> TestOutput:
        # Validate test_id format before interpolating into filter
        UUID(str(test_id))

        # Reuse existing CRUD with OData filter (multi-tenant safe)
        filter_str = f"test_run_id eq {self.reference_test_run_id} and test_id eq {test_id}"
        results = test_result_crud.get_test_results(
            db,
            limit=1,
            filter=filter_str,
            organization_id=organization_id,
            user_id=user_id,
        )

        if not results or not results[0].test_output:
            raise ValueError(
                f"No stored output for test {test_id} in run {self.reference_test_run_id}"
            )

        logger.debug(
            f"[TestResultOutput] Loaded stored output for test {test_id} "
            f"from run {self.reference_test_run_id}"
        )

        return TestOutput(
            response=results[0].test_output,
            execution_time=0,
            source="test_result",
        )


class TraceOutput(OutputProvider):
    """Stored output from Trace records -- single-turn tests.

    A single trace_id maps to multiple spans (one per LLM call, tool call,
    etc.).  The **root span** (``parent_span_id IS NULL``) carries the
    top-level input/output of the endpoint invocation.

    Input/output storage conventions (in priority order):

    1. **Span events** -- the SDK records ``ai.prompt`` events (with
       ``ai.prompt.content``) and ``ai.completion`` events (with
       ``ai.completion.content``).  Agent-level I/O uses ``ai.agent.input``
       / ``ai.agent.output`` events.
    2. **Span attributes** -- ``ai.agent.input`` / ``ai.agent.output``
       attributes, or ``function.kwargs`` / ``function.result``.
    3. **Legacy attributes** -- ``gen_ai.prompt`` / ``gen_ai.completion``
       (older OpenTelemetry semantic conventions).

    Uses ``get_trace_by_id()`` for multi-tenant safe lookup.  The
    returned spans are ordered by ``start_time``; the first span with
    ``parent_span_id IS NULL`` is treated as the root.
    """

    def __init__(self, trace_id: str, project_id: Optional[str] = None):
        self.trace_id = trace_id
        self.project_id = project_id

    async def get_output(
        self,
        *,
        db,
        organization_id,
        test_id=None,
        **kwargs,
    ) -> TestOutput:
        # Reuse existing CRUD for trace retrieval
        traces = get_trace_by_id(
            db,
            trace_id=self.trace_id,
            project_id=self.project_id,
            organization_id=organization_id,
        )

        if not traces:
            raise ValueError(f"No traces found for trace_id {self.trace_id}")

        # Extract input/output from the root span
        response = self._build_response_from_traces(traces)
        # So metrics that declare `trace` read this whole trace, not only its root.
        response["trace_id"] = self.trace_id
        # The trace may sit in another project than the endpoint the test names.
        response["trace_project_id"] = str(traces[0].project_id)
        return TestOutput(response=response, execution_time=0, source="trace")

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _find_root_span(self, traces):
        """Return the root span (parent_span_id is None/empty).

        Falls back to the first span if no explicit root is found.
        """
        for span in traces:
            if not span.parent_span_id:
                return span
        return traces[0]

    def _build_response_from_traces(self, traces) -> Dict[str, Any]:
        """Extract input/output from the root span of a single-turn trace.

        Extraction priority (first non-empty value wins):

        1. **Events** on the root span:
           - ``ai.agent.input`` event  -> input
           - ``ai.agent.output`` event -> output
           - ``ai.prompt`` event       -> input  (LLM-level)
           - ``ai.completion`` event   -> output (LLM-level)

        2. **Attributes** on the root span:
           - ``ai.agent.input``  / ``ai.agent.output``
           - ``function.kwargs`` / ``function.result``
           - ``gen_ai.prompt``   / ``gen_ai.completion``  (legacy)

        3. **Fallback**: ``span_name`` as input, empty string as output.

        Returns:
            Dict with ``input`` and ``output`` keys.
        """
        root = self._find_root_span(traces)
        input_text: Optional[str] = None
        output_text: Optional[str] = None

        # --- 1. Extract from span events (preferred) ---
        events = root.events or []
        input_text, output_text = self._extract_from_events(events)

        # --- 2. Extract from span attributes (fallback) ---
        if input_text is None or output_text is None:
            attrs = root.attributes or {}
            attr_input, attr_output = self._extract_from_attributes(attrs)
            if input_text is None:
                input_text = attr_input
            if output_text is None:
                output_text = attr_output

        # --- 3. Last-resort fallback ---
        if input_text is None:
            input_text = root.span_name or ""
        if output_text is None:
            output_text = ""

        return {"input": input_text, "output": output_text}

    @staticmethod
    def _extract_from_events(events) -> tuple:
        """Extract input/output from span events.

        Returns:
            (input_text, output_text) -- either may be None.
        """
        input_text: Optional[str] = None
        output_text: Optional[str] = None

        for event in events:
            name = event.get("name", "") if isinstance(event, dict) else ""
            event_attrs = event.get("attributes", {}) if isinstance(event, dict) else {}

            # Agent-level events (highest priority for root span)
            if name == "ai.agent.input" and input_text is None:
                input_text = event_attrs.get("ai.agent.input")
            elif name == "ai.agent.output" and output_text is None:
                output_text = event_attrs.get("ai.agent.output")
            # LLM-level events
            elif name == "ai.prompt" and input_text is None:
                input_text = event_attrs.get("ai.prompt.content")
            elif name == "ai.completion" and output_text is None:
                output_text = event_attrs.get("ai.completion.content")

        return input_text, output_text

    @staticmethod
    def _extract_from_attributes(attrs: Dict[str, Any]) -> tuple:
        """Extract input/output from span attributes.

        Returns:
            (input_text, output_text) -- either may be None.
        """
        input_text: Optional[str] = None
        output_text: Optional[str] = None

        # Agent-level attributes
        if attrs.get("ai.agent.input"):
            input_text = attrs["ai.agent.input"]
        if attrs.get("ai.agent.output"):
            output_text = attrs["ai.agent.output"]

        # Function I/O attributes
        if input_text is None and attrs.get("function.kwargs"):
            input_text = attrs["function.kwargs"]
        if output_text is None and attrs.get("function.result"):
            output_text = attrs["function.result"]

        # Legacy OpenTelemetry semantic conventions
        if input_text is None and attrs.get("gen_ai.prompt"):
            input_text = attrs["gen_ai.prompt"]
        if output_text is None and attrs.get("gen_ai.completion"):
            output_text = attrs["gen_ai.completion"]

        return input_text, output_text
