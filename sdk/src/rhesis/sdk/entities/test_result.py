from __future__ import annotations

from enum import StrEnum
from typing import TYPE_CHECKING, Any, ClassVar, Dict, List, NoReturn, Optional, Union

from pydantic import Field

from rhesis.sdk.clients import APIClient, Endpoints, Methods

if TYPE_CHECKING:
    from rhesis.sdk.entities.annotation import Annotation, Verdict
    from rhesis.sdk.entities.file import File
    from rhesis.sdk.entities.trace import Trace

    # Resolved in entities/test.py: the spec imports metrics, which import this module.
    from rhesis.sdk.spec import TestOutput, TestSpec
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.entities.base_entity import BaseEntity
from rhesis.sdk.entities.metric_result import StoredMetricResults, StoredMetricResultsField
from rhesis.sdk.entities.status import Status

ENDPOINT = Endpoints.TEST_RESULTS


class Execution(StrEnum):
    """Whether a result's test ran to a verdict."""

    NOT_RUN = "not_run"
    RUNNING = "running"
    OK = "ok"
    ERROR = "error"
    CANCELLED = "cancelled"


class ResultVerdict(StrEnum):
    """A result's verdict, set only when its execution is ``ok``."""

    PASS = "pass"
    FAIL = "fail"
    INCONCLUSIVE = "inconclusive"


class TestResult(BaseEntity):
    """Test result entity representing execution results from tests.

    Note: This is NOT a pytest test class, despite the 'Test' prefix.
    """

    __test__ = False  # Tell pytest to ignore this class
    endpoint: ClassVar[Endpoints] = ENDPOINT
    test_run_id: Optional[str] = None
    test_id: Optional[str] = None
    status_id: Optional[str] = None
    status: Optional[Status] = None
    execution: Optional[Execution] = None
    verdict: Optional[ResultVerdict] = None
    # Which repeat of the test within its run, from 0.
    repeat_index: int = 0
    # The test as it ran; later edits to the test don't change it.
    test_spec: Optional[TestSpec] = None
    test_output: Optional[TestOutput] = None
    test_metrics: Optional[Dict[str, Any]] = None
    # Read-only projections of the annotations on this result, embedded by the
    # backend so a grid can render a verdict without a second request.
    last_annotation: Optional[Dict[str, Any]] = None
    matches_annotation: Optional[bool] = None
    annotation_summary: Optional[Dict[str, Any]] = None
    # The trace of the result's first root span, and its stored results: one row per
    # metric, and one per span or reply a per-span or per-reply metric judged. Read routes
    # only.
    trace_id: Optional[str] = None
    # The project the result's trace is stored in, which reading that trace needs.
    project_id: Optional[str] = None
    metric_results: StoredMetricResultsField = Field(default_factory=StoredMetricResults)
    id: Optional[str] = None

    def get_files(self) -> List["File"]:
        """Get all files attached to this test result.

        Returns:
            List of File instances.
        """
        from rhesis.sdk.entities.file import File

        if not self.id:
            raise ValueError("TestResult must have an ID to get files")
        client = APIClient()
        results = client.send_request(
            endpoint=self.endpoint,
            method=Methods.GET,
            url_params=f"{self.id}/files",
        )
        return [File.model_validate(r) for r in results]

    def get_traces(self, limit: Optional[int] = None) -> List["Trace"]:
        """Get the traces recorded while this result was produced.

        What the endpoint actually did to answer the test, which is where a
        failure explains itself.
        """
        from rhesis.sdk.entities.trace import Traces

        if not self.id:
            raise ValueError("TestResult must have an ID to get traces")
        return Traces.for_test_result(self.id, limit=limit)

    def get_annotations(self) -> List["Annotation"]:
        """Get every annotation on this test result.

        Full rows, unlike the ``annotation_summary`` projection above: comments,
        author and resolved state.
        """
        from rhesis.sdk.entities.annotation import AnnotatableEntity, Annotations

        if not self.id:
            raise ValueError("TestResult must have an ID to get annotations")
        return Annotations.for_entity(AnnotatableEntity.TEST_RESULT, self.id)

    def annotate(
        self,
        verdict: Union["Verdict", str],
        comment: Optional[str] = None,
        *,
        metric: Optional[str] = None,
        reply: Optional[Union[int, str]] = None,
    ) -> "Annotation":
        """Record a human verdict on this result, overriding the automated one.

        ``verdict`` is named rather than looked up: ``"pass"`` or ``"fail"``.

        Target one metric by name or one reply by its number to judge just that part and
        leave the rest on their automated verdicts; name neither to judge the
        result as a whole.

            result.annotate("fail", "Cites a policy that does not exist.")
            result.annotate("pass", "Relevant after all.", metric="Answer Relevancy")
        """
        from rhesis.sdk.entities.annotation import AnnotatableEntity, Annotations

        if not self.id:
            raise ValueError("TestResult must have an ID to annotate")
        return Annotations.create(
            AnnotatableEntity.TEST_RESULT,
            self.id,
            verdict,
            comment,
            metric=metric,
            reply=reply,
        )


class TestResults(BaseCollection):
    endpoint = ENDPOINT
    entity_class = TestResult

    @classmethod
    def stats(cls, *args: Any, **kwargs: Any) -> NoReturn:
        raise NotImplementedError(
            "TestResults.stats() has been removed. Use Insights(entity='test_result', ...) "
            "or Insights(entity='metric', ...) directly. See https://docs.rhesis.ai/sdk/insights."
        )
