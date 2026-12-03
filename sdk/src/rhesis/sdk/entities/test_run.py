from enum import Enum
from typing import Any, ClassVar, Dict, List, NoReturn, Optional

from pydantic import field_validator

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.entities.base_entity import BaseEntity, handle_http_errors

ENDPOINT = Endpoints.TEST_RUNS


class RunStatus(str, Enum):
    """Enum for test run statuses."""

    PROGRESS = "Progress"
    COMPLETED = "Completed"
    PARTIAL = "Partial"
    FAILED = "Failed"


class TestRun(BaseEntity):
    __test__ = False
    endpoint: ClassVar[Endpoints] = ENDPOINT
    endpoint_id: Optional[str] = None
    test_set_id: Optional[str] = None
    schedule_id: Optional[str] = None
    run_config: Optional[Dict[str, Any]] = None
    name: Optional[str] = None
    user_id: Optional[str] = None
    organization_id: Optional[str] = None
    status: Optional[RunStatus] = None
    attributes: Optional[Dict[str, Any]] = None
    owner_id: Optional[str] = None
    assignee_id: Optional[str] = None
    id: Optional[str] = None

    @property
    def experiment_summary(self) -> Optional[Dict[str, Any]]:
        """Parameter experiment snapshot stored at queue time, if any.

        Returns a dict with keys ``experiment_id``, ``version``,
        ``source``, ``source_environment``, ``experiment_name``, and
        ``parameters`` (the resolved values) when the run was
        executed with parameter management, or ``None`` otherwise.
        """
        if not self.attributes:
            return None
        exp_id = self.attributes.get("parameter_experiment_id")
        if exp_id is None:
            return None
        src = self.attributes.get("parameter_source")
        if src == "label":
            src = "environment"
        src_env = self.attributes.get("parameter_source_environment")
        if src_env is None:
            src_env = self.attributes.get("parameter_source_label")
        return {
            "experiment_id": exp_id,
            "version": self.attributes.get("parameter_version"),
            "source": src,
            "source_environment": src_env,
            "experiment_name": self.attributes.get("parameter_experiment_name"),
            "parameters": self.attributes.get("parameters", {}),
        }

    @field_validator("status", mode="before")
    @classmethod
    def extract_status(cls, v: Any) -> Optional[str]:
        """Extract name from nested dict if backend returns full Status object."""
        return v.get("name") if isinstance(v, dict) else v

    def get_annotations(self):
        """Get every annotation left anywhere in this test run.

        Covers the run's test results and the traces it produced, scoped
        server-side rather than joined here.
        """
        from rhesis.sdk.entities.annotation import Annotations

        if self.id is None:
            raise ValueError("Test run ID is required")
        return Annotations.for_test_run(self.id)

    def get_traces(self, limit: Optional[int] = None):
        """Get the traces this test run produced.

        One trace per test execution, with what the endpoint did to answer it.
        """
        from rhesis.sdk.entities.trace import Traces

        if self.id is None:
            raise ValueError("Test run ID is required")
        return Traces.for_test_run(self.id, limit=limit)

    def get_test_results(self):
        """Get all test results for this test run.

        Returns:
            List of test results for this test run
        """
        if self.id is None:
            raise ValueError("Test run ID is required")
        client = APIClient()

        params = {"$filter": f"test_run_id eq '{self.id}'"}

        response = client.send_request(
            endpoint=Endpoints.TEST_RESULTS,
            method=Methods.GET,
            params=params,
        )
        return response

    def stats(self, *args: Any, **kwargs: Any) -> NoReturn:
        raise NotImplementedError(
            "TestRun.stats() has been removed. Use Insights(entity='test_run', "
            "filters={'test_run_ids': [self.id]}, ...) directly. "
            "See https://docs.rhesis.ai/sdk/insights."
        )


class TestRuns(BaseCollection):
    endpoint = ENDPOINT
    entity_class = TestRun

    @classmethod
    @handle_http_errors
    def get_batch(cls, batch_id: str) -> Optional[Dict[str, Any]]:
        """A batch of runs started together: each run with its results so far, and totals.

        ``skipped`` names the sets the batch left out, each with ``test_set`` and ``reason``,
        so a run count below the number of sets carrying the tag has an explanation.

        Example:
            >>> batch = TestRuns.get_batch(batch_id)
            >>> batch["status"], batch["totals"]["passed"]
        """
        return APIClient().send_request(
            endpoint=cls.endpoint, method=Methods.GET, url_params=f"batches/{batch_id}"
        )

    @classmethod
    @handle_http_errors
    def list_batches(
        cls,
        *,
        test_set_tag: Optional[str] = None,
        schedule_id: Optional[str] = None,
        limit: int = 20,
    ) -> List[Dict[str, Any]]:
        """Batches of runs, newest first, each with its status, run count and totals so far.

        Each row also carries ``skipped``, the sets that batch left out. Narrowing by
        ``test_set_tag`` or ``schedule_id`` is how you compare a nightly batch against the
        ones before it.

        Args:
            test_set_tag: Only batches started for this set tag.
            schedule_id: Only batches this schedule started.
            limit: At most this many batches, 1 to 100.

        Example:
            >>> runs = TestRuns.list_batches(test_set_tag="nightly", limit=5)
            >>> [(g["batch_id"], g["totals"]["passed"]) for g in runs]
        """
        params: Dict[str, Any] = {"limit": limit}
        if test_set_tag is not None:
            params["test_set_tag"] = test_set_tag
        if schedule_id is not None:
            params["schedule_id"] = str(schedule_id)
        response = APIClient().send_request(
            endpoint=cls.endpoint, method=Methods.GET, url_params="batches", params=params
        )
        return list(response or [])

    @classmethod
    def stats(cls, *args: Any, **kwargs: Any) -> NoReturn:
        raise NotImplementedError(
            "TestRuns.stats() has been removed. Use Insights(entity='test_run', ...) "
            "directly. See https://docs.rhesis.ai/sdk/insights."
        )
