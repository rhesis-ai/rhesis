import csv
import json
import logging
import uuid as uuid_mod
import warnings
from enum import Enum
from http import HTTPStatus
from pathlib import Path
from typing import TYPE_CHECKING, Any, ClassVar, Dict, List, Optional, Union

import requests
from jinja2 import Template
from pydantic import BaseModel, Field, PrivateAttr, field_validator

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.config import TEST_SET_SYNC_TIMEOUT
from rhesis.sdk.entities import BaseEntity, Endpoint
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.entities.base_entity import handle_http_errors
from rhesis.sdk.entities.prompt import Prompt
from rhesis.sdk.entities.requirement import Requirement
from rhesis.sdk.entities.run_metrics import (
    MetricRef,
    metric_id_of,
    metric_list,
    run_metric,
)
from rhesis.sdk.entities.test import Test, check_key
from rhesis.sdk.enums import ExecutionMode, TestType
from rhesis.sdk.errors import RhesisAPIError
from rhesis.sdk.models.base import BaseLLM

if TYPE_CHECKING:
    from rhesis.sdk.metrics.metric import Metric


TOO_OLD_FOR_FILES = "This Rhesis instance is too old for test sets kept as files: upgrade it."


class CheckResult(BaseModel):
    """Result of a single preflight check."""

    check_id: str
    label: str
    status: str
    message: Optional[str] = None
    detail: Optional[str] = None

    def __str__(self) -> str:
        icon = {
            "passed": "+",
            "failed": "X",
            "warning": "!",
            "skipped": "-",
        }.get(self.status, "?")
        line = f"[{icon}] {self.label}: {self.status}"
        if self.message:
            line += f" - {self.message}"
        return line


class PreflightResult(BaseModel):
    """Aggregate result of all preflight checks."""

    checks: List[CheckResult]
    summary: str
    passed_count: int = 0
    failed_count: int = 0
    warnings_count: int = 0
    skipped_count: int = 0

    @property
    def passed(self) -> bool:
        return self.summary == "passed"

    def __str__(self) -> str:
        lines = ["Preflight Check Results", "=" * 40]
        for c in self.checks:
            lines.append(str(c))
        lines.append("-" * 40)
        lines.append(
            f"Summary: {self.summary}  "
            f"(passed={self.passed_count}, failed={self.failed_count}, "
            f"warnings={self.warnings_count}, skipped={self.skipped_count})"
        )
        return "\n".join(lines)


logger = logging.getLogger(__name__)

ENDPOINT = Endpoints.TEST_SETS


class TestSetProperties(BaseModel):
    model_config = {"json_schema_extra": {"title": "Output"}}

    name: str
    description: str
    short_description: str


class TagMatch(str, Enum):
    """Whether a test needs any of the chosen tags, or every one of them."""

    ANY = "any"
    ALL = "all"


class TestTag(BaseModel):
    """A tag on a test set's tests, and how many of them carry it."""

    __test__ = False

    name: str
    test_count: int

    def __str__(self) -> str:
        return f"{self.name} ({self.test_count})"


def synced_versions(saved: Dict[str, Any]) -> Dict[str, Any]:
    """What a run needs to play exactly what a sync saved."""
    versions: Dict[str, Any] = {
        kind: [version["id"] for version in saved[kind]] for kind in ("tests", "metrics")
    }
    if saved.get("requirements"):
        versions["requirements"] = {
            requirement["id"]: [metric["id"] for metric in requirement["metrics"]]
            for requirement in saved["requirements"]
        }
    if saved.get("holdout"):
        versions["holdout"] = saved["holdout"]
    return versions


class TestSet(BaseEntity):
    endpoint: ClassVar[Endpoints] = ENDPOINT
    _push_required_fields: ClassVar[tuple[str, ...]] = ("name", "test_set_type")
    _update_exclude_fields: ClassVar[tuple[str, ...]] = (
        "tests",
        "categories",
        "topics",
        "requirements",
        "test_count",
        "test_set_type",
        "metadata",
        "id",
        "key",
        "holdout",
    )

    id: Optional[str] = None
    # Names the test set for good when it is kept as a file: the file's name.
    key: Optional[str] = None
    # For a test set with a key: the share of its tests, picked by their keys, whose results
    # `rhesis run` shows only as a total.
    holdout: Optional[float] = Field(default=None, gt=0, lt=1)
    _path: Optional[Path] = PrivateAttr(default=None)
    # What push() saved of a test set kept as a file, for execute() to run.
    _versions: Optional[Dict[str, Any]] = PrivateAttr(default=None)
    tests: Optional[list[Test]] = None
    # The metrics that judge every test, for a new test set: names, or metrics. On a saved
    # one, use get_metrics(), add_metric() and remove_metric().
    metrics: Optional[List[Any]] = Field(default=None, exclude=True)
    categories: Optional[list[str]] = None
    topics: Optional[list[str]] = None
    # Names, or for a test set with a key a Requirement with its description and metrics.
    requirements: Optional[list[Union[str, Requirement]]] = None
    test_count: Optional[int] = None
    name: Optional[str] = None
    description: Optional[str] = None
    short_description: Optional[str] = None
    test_set_type: Optional[TestType] = None
    metadata: Optional[dict] = None

    @field_validator("key")
    @classmethod
    def _valid_key(cls, value: Optional[str]) -> Optional[str]:
        return check_key(value)

    @field_validator("test_set_type", mode="before")
    @classmethod
    def extract_test_set_type(cls, v: Any) -> Optional[str]:
        """Extract type_value from nested dict if backend returns full TypeLookup object.

        Handles multiple input types:
        - None: returns None
        - TestType enum: returns the enum value string
        - str: returns as-is (Pydantic handles enum conversion)
        - dict: extracts 'type_value' key (backend API response format)
        """
        if v is None:
            return None
        if isinstance(v, TestType):
            return v.value
        if isinstance(v, str):
            return v
        if isinstance(v, dict):
            return v.get("type_value")
        return v

    @handle_http_errors
    def fetch_tests(self, skip: int = 0, limit: int = 100) -> List[Test]:
        """Fetch tests associated with this test set from the API.

        Args:
            skip: Number of tests to skip (for pagination). Defaults to 0.
            limit: Maximum number of tests to fetch. Defaults to 100.

        Returns:
            List of Test objects associated with this test set.

        Raises:
            ValueError: If test set ID is not set.
            RhesisAPIError: If the API request fails.

        Example:
            >>> test_set = TestSet(id='test-set-123')
            >>> tests = test_set.fetch_tests()
            >>> print(f"Fetched {len(tests)} tests")
        """
        if not self.id:
            raise ValueError("Test set ID must be set before fetching tests")

        client = APIClient()
        response = client.send_request(
            endpoint=self.endpoint,
            method=Methods.GET,
            url_params=f"{self.id}/tests",
            params={"skip": skip, "limit": limit},
        )

        if response:
            self.tests = [Test.model_validate(t) for t in response]
            self.test_count = len(self.tests)
            return self.tests
        return []

    def get_annotations(self):
        """Every annotation whose parent ran under this test set.

        Covers the results and traces its runs produced, scoped server-side
        rather than joined here.
        """
        from rhesis.sdk.entities.annotation import Annotations

        if not self.id:
            raise ValueError("TestSet must have an ID to get annotations")
        return Annotations.for_test_set(self.id)

    def pull(self, include_tests: bool = True) -> "TestSet":
        """Pull the test set from the database and update this instance.

        Args:
            include_tests: If True (default), also fetches associated tests.

        Returns:
            TestSet: Returns self for method chaining.

        Example:
            >>> test_set = TestSet(id='test-set-123')
            >>> test_set.pull()  # Fetches test set metadata and tests
            >>> print(f"Test set has {len(test_set.tests)} tests")
        """
        # Call parent pull() to get test set metadata
        super().pull()

        # Fetch tests if requested
        if include_tests:
            self.fetch_tests()

        return self

    # ------------------------------------------------------------------
    # Private helpers
    # ------------------------------------------------------------------

    def _resolve_metrics(self, metrics: List[MetricRef]) -> List[Dict[str, Any]]:
        """Resolve a mixed list of metric dicts / names, keeping each run target."""
        client = APIClient()
        return [run_metric(m, client) for m in metric_list(metrics)]

    def _resolve_run_id(self, run: Union[str, Any]) -> str:
        """Resolve a test run reference to an ID.

        Accepts a TestRun instance, a UUID string, or a test run name.
        """
        if hasattr(run, "id") and run.id:
            return str(run.id)

        run_str = str(run)

        try:
            uuid_mod.UUID(run_str)
            return run_str
        except ValueError:
            pass

        # Treat as a name
        from rhesis.sdk.entities.test_run import TestRuns

        resolved = TestRuns.pull(name=run_str)
        if resolved is None or not getattr(resolved, "id", None):
            raise ValueError(f"Test run not found: {run_str}")
        return str(resolved.id)

    def _build_execution_body(
        self,
        *,
        mode: Union[str, ExecutionMode] = ExecutionMode.PARALLEL,
        metrics: Optional[List[MetricRef]] = None,
        reference_test_run_id: Optional[str] = None,
        execution_model_id: Optional[str] = None,
        evaluation_model_id: Optional[str] = None,
        experiment_id: Optional[str] = None,
        version: Optional[str] = None,
        environment: Optional[str] = None,
        tests_tagged: Optional[List[str]] = None,
        tests_tagged_match: Union[str, TagMatch] = TagMatch.ANY,
        trials: int = 1,
    ) -> Dict[str, Any]:
        """Build the request body for the execute endpoint."""
        resolved_mode = ExecutionMode.from_string(mode)
        body: Dict[str, Any] = {
            "execution_options": {
                "execution_mode": resolved_mode.value,
            },
        }
        if trials != 1:
            body["execution_options"]["trials"] = trials
        if metrics:
            body["metrics"] = self._resolve_metrics(metrics)
        if reference_test_run_id:
            body["reference_test_run_id"] = reference_test_run_id
        if execution_model_id:
            body["execution_model_id"] = execution_model_id
        if evaluation_model_id:
            body["evaluation_model_id"] = evaluation_model_id
        if experiment_id is not None:
            body["experiment_id"] = str(experiment_id)
        if version is not None:
            body["version"] = version
        if environment is not None:
            body["environment"] = environment
        if tests_tagged:
            body["tests_tagged"] = list(tests_tagged)
            body["tests_tagged_match"] = TagMatch(tests_tagged_match).value
        if self._versions:
            body["versions"] = self._versions
        return body

    # ------------------------------------------------------------------
    # Preflight
    # ------------------------------------------------------------------

    @handle_http_errors
    def preflight(
        self,
        endpoint: Endpoint,
        *,
        metrics: Optional[List[MetricRef]] = None,
        execution_model_id: Optional[str] = None,
        evaluation_model_id: Optional[str] = None,
    ) -> PreflightResult:
        """Run preflight checks before executing.

        Validates endpoint connectivity, model configuration,
        and metric coverage. Blocks until all checks complete.

        Args:
            endpoint: The endpoint to validate against.
            metrics: Optional custom metrics (same format as execute).
            execution_model_id: Optional execution model override.
            evaluation_model_id: Optional evaluation model override.

        Returns:
            PreflightResult with per-check statuses and an overall summary.

        Raises:
            RhesisAPIError: If the API request fails.

        Example:
            >>> result = test_set.preflight(endpoint)
            >>> if result.passed:
            ...     test_set.execute(endpoint)
            >>> else:
            ...     print(result)
        """
        if not self.id:
            raise ValueError("Test set ID must be set before running preflight")

        body: Dict[str, Any] = {
            "test_set_id": self.id,
            "endpoint_id": str(endpoint.id),
            "mode": "sync",
        }

        if metrics:
            resolved = self._resolve_metrics(metrics)
            body["selected_metrics"] = resolved
            body["metric_mode"] = "define_custom"

        if execution_model_id:
            body["execution_model_id"] = execution_model_id
        if evaluation_model_id:
            body["evaluation_model_id"] = evaluation_model_id

        client = APIClient()
        response = client.send_request(
            endpoint=Endpoints.PREFLIGHT_CHECKS,
            method=Methods.POST,
            data=body,
        )

        checks = [CheckResult(**c) for c in response.get("checks", [])]
        return PreflightResult(
            checks=checks,
            summary=response.get("summary", "unknown"),
            passed_count=response.get("passed", 0),
            failed_count=response.get("failed", 0),
            warnings_count=response.get("warnings", 0),
            skipped_count=response.get("skipped", 0),
        )

    # ------------------------------------------------------------------
    # Execution
    # ------------------------------------------------------------------

    @handle_http_errors
    def execute(
        self,
        endpoint: Endpoint,
        *,
        experiment: Optional[Any] = None,
        parameters: Optional[Dict[str, Any]] = None,
        mode: Union[str, ExecutionMode] = ExecutionMode.PARALLEL,
        metrics: Optional[List[MetricRef]] = None,
        execution_model_id: Optional[str] = None,
        evaluation_model_id: Optional[str] = None,
        experiment_id: Optional[str] = None,
        version: Optional[str] = None,
        environment: Optional[str] = None,
        tests_tagged: Optional[List[str]] = None,
        tests_tagged_match: Union[str, TagMatch] = TagMatch.ANY,
        trials: int = 1,
    ) -> Optional[Dict[str, Any]]:
        """Execute the test set against the given endpoint.

        After ``push()`` of a test set kept as a file, the versions it saved run, whatever
        branch the test set shows on the platform.

        Args:
            endpoint: The endpoint to execute tests against.
            experiment: An ``Experiment`` object. Extracts its id and
                latest version automatically. Mutually exclusive with
                ``experiment_id``.
            parameters: Inline parameter values to commit before
                executing.  Requires ``experiment=`` so the values can
                be committed as an immutable version.  The commit
                happens automatically — no separate ``commit()`` call
                is needed.
            mode: Execution mode -- ``ExecutionMode.PARALLEL`` (default),
                ``ExecutionMode.SEQUENTIAL``, or ``"parallel"`` / ``"sequential"``.
            metrics: Optional list of metrics for this execution.
                Overrides test set and requirement metrics.  Each item
                is a ``Metric``, its name or id, or a dict with ``"id"`` or
                ``"name"`` and an optional ``"target"`` that replaces the
                metric's saved target for this run (a preset such as
                ``"retrieval"``, a target dict, or a ``Target``).
            execution_model_id: Optional model ID to override the default
                execution model for multi-turn tests (Penelope).
            evaluation_model_id: Optional model ID to override the default
                evaluation model (LLM as Judge).
            experiment_id: Optional experiment UUID string.  When passed
                without ``version``, the backend resolves to the
                experiment's latest version automatically.
            version: Optional version pin for parameter resolution.
            environment: Optional environment name for parameter resolution.
            tests_tagged_match: ``"any"`` (default) runs a test carrying any of
                ``tests_tagged``; ``"all"`` runs only the tests carrying every one.
            tests_tagged: Optional tag names. Only the tests carrying any of
                them run; omit to run every test in the set.
            trials: How often each test plays, 1 (default) to 10. One failed trial
                fails the test, and each trial counts as a test execution.

        Returns:
            Dict containing the execution submission response.

        Raises:
            ValueError: If test set ID is not set, or if both
                ``experiment`` and ``experiment_id`` are provided.
            RhesisAPIError: If the API request fails.

        Example:
            >>> test_set = TestSets.pull(name="Safety Tests")
            >>> endpoint = Endpoints.pull(name="GPT-4o")
            >>> result = test_set.execute(endpoint)
            >>> # With an Experiment object
            >>> result = test_set.execute(endpoint, experiment=exp)
            >>> # Inline parameters (auto-commits, then executes)
            >>> result = test_set.execute(
            ...     endpoint, experiment=exp, parameters={"temperature": 0.9}
            ... )
            >>> # Raw experiment_id (resolves to latest version)
            >>> result = test_set.execute(endpoint, experiment_id="<uuid>")
            >>> # Only the tests tagged "smoke"
            >>> result = test_set.execute(endpoint, tests_tagged=["smoke"])
            >>> # Each test three times
            >>> result = test_set.execute(endpoint, trials=3)
        """
        if not self.id:
            raise ValueError("Test set ID must be set before executing")

        if experiment is not None and experiment_id is not None:
            raise ValueError("Pass 'experiment' or 'experiment_id', not both")

        if parameters is not None and experiment is None:
            raise ValueError("parameters= requires experiment= to commit to")

        if experiment is not None:
            if parameters is not None:
                experiment.commit(parameters)
            if experiment.latest_version is None:
                raise ValueError(
                    "Experiment has no versions. Call experiment.commit(values) "
                    "first, or pass parameters= to commit inline."
                )
            experiment_id = str(experiment.id)
            version = experiment.latest_version

        body = self._build_execution_body(
            mode=mode,
            metrics=metrics,
            execution_model_id=execution_model_id,
            evaluation_model_id=evaluation_model_id,
            experiment_id=experiment_id,
            version=version,
            environment=environment,
            tests_tagged=tests_tagged,
            tests_tagged_match=tests_tagged_match,
            trials=trials,
        )
        client = APIClient()
        return client.send_request(
            endpoint=self.endpoint,
            method=Methods.POST,
            url_params=f"{self.id}/execute/{endpoint.id}",
            data=body,
        )

    @handle_http_errors
    def rescore(
        self,
        endpoint: Endpoint,
        run: Optional[Union[str, Any]] = None,
        *,
        mode: Union[str, ExecutionMode] = ExecutionMode.PARALLEL,
        metrics: Optional[List[MetricRef]] = None,
        evaluation_model_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Re-score outputs from an existing test run.

        Re-evaluates metrics on stored outputs without calling the
        endpoint again.

        Args:
            endpoint: The endpoint the original run was executed
                against.
            run: The test run whose outputs to re-score.  Accepts:

                - A ``TestRun`` instance
                - A string test run ID (UUID)
                - A string test run name (resolved via
                  ``TestRuns`` collection)
                - ``None`` (default) -- uses the latest completed run

            mode: Execution mode -- ``ExecutionMode.PARALLEL`` (default),
                ``ExecutionMode.SEQUENTIAL``, or ``"parallel"`` / ``"sequential"``.
            metrics: Optional list of metrics for re-scoring, as for
                ``execute``. A ``"target"`` judges the metric on another
                target in this re-score only; the metric keeps its own.
            evaluation_model_id: Optional model ID to override the default
                evaluation model (LLM as Judge) for re-scoring.

        Returns:
            Dict containing the execution submission response.

        Raises:
            ValueError: If test set ID is not set or no completed
                run is found when *run* is ``None``.
            RhesisAPIError: If the API request fails.

        Example:
            >>> test_set.rescore(endpoint)
            >>> test_set.rescore(endpoint, run="Safety - Run 42")
            >>> test_set.rescore(endpoint, metrics=["Accuracy"])
            >>> test_set.rescore(
            ...     endpoint, metrics=[{"name": "Answer Relevancy", "target": "retrieval"}]
            ... )
            >>> test_set.rescore(endpoint, evaluation_model_id="<uuid>")
        """
        if not self.id:
            raise ValueError("Test set ID must be set before rescoring")

        if run is None:
            try:
                last = self.last_run(endpoint)
            except RhesisAPIError as e:
                if e.status_code == 404:
                    raise ValueError(
                        "No completed test run found for this test set and endpoint"
                    ) from e
                raise
            if not last:
                raise ValueError("No completed test run found for this test set and endpoint")
            run_id = str(last["id"])
        else:
            run_id = self._resolve_run_id(run)

        body = self._build_execution_body(
            mode=mode,
            metrics=metrics,
            reference_test_run_id=run_id,
            evaluation_model_id=evaluation_model_id,
        )
        client = APIClient()
        return client.send_request(
            endpoint=self.endpoint,
            method=Methods.POST,
            url_params=f"{self.id}/execute/{endpoint.id}",
            data=body,
        )

    @handle_http_errors
    def last_run(self, endpoint: Endpoint) -> Optional[Dict[str, Any]]:
        """Get the most recent completed test run.

        Returns a summary dict for the latest completed run of this
        test set against the given endpoint, or ``None`` if no
        completed run exists.

        The dict contains: ``id``, ``nano_id``, ``name``, ``status``,
        ``created_at``, ``test_count``, and ``pass_rate``.

        Args:
            endpoint: The endpoint to look up the last run for.

        Raises:
            ValueError: If test set ID is not set.
            RhesisAPIError: If the API request fails.

        Example:
            >>> last = test_set.last_run(endpoint)
            >>> if last:
            ...     print(last["pass_rate"])
        """
        if not self.id:
            raise ValueError("Test set ID must be set before fetching last run")

        client = APIClient()
        return client.send_request(
            endpoint=self.endpoint,
            method=Methods.GET,
            url_params=f"{self.id}/last-run/{endpoint.id}",
        )

    # ------------------------------------------------------------------
    # Test association
    # ------------------------------------------------------------------

    def _resolve_test_id(self, test: Union[Test, Dict[str, Any], str]) -> str:
        """Resolve a test reference to an ID.

        Accepts a Test instance, a dict with an ``"id"`` key, or a UUID string.

        Args:
            test: Test reference to resolve.

        Returns:
            The test ID as a string.

        Raises:
            ValueError: If the test reference cannot be resolved.
        """
        if isinstance(test, Test) and test.id:
            return str(test.id)
        if isinstance(test, dict):
            tid = test.get("id")
            if not tid:
                raise ValueError("Test dict must contain an 'id' key")
            return str(tid)
        test_str = str(test)
        try:
            uuid_mod.UUID(test_str)
            return test_str
        except ValueError:
            raise ValueError(
                f"Cannot resolve test reference: {test_str!r}. "
                "Provide a Test instance, a dict with 'id', or a UUID string."
            )

    @handle_http_errors
    def add_tests(self, tests: List[Union[Test, Dict[str, Any], str]]) -> Optional[Dict[str, Any]]:
        """Associate existing tests with this test set.

        Uses the bulk associate endpoint to link already-created tests
        to this test set.

        Args:
            tests: Tests to associate. Each item can be a ``Test``
                instance (with ``id`` set), a dict with an ``"id"`` key,
                or a UUID string.

        Returns:
            Dict with association results including ``success``,
            ``total_tests``, and ``message``.

        Raises:
            ValueError: If test set ID is not set or a test reference
                cannot be resolved.
            RhesisAPIError: If the API request fails.

        Example:
            >>> test_set = TestSets.pull(name="Safety Tests")
            >>> test_set.add_tests([test1, test2])
            >>> test_set.add_tests(["<uuid>", {"id": "<uuid>"}])
        """
        if not self.id:
            raise ValueError("Test set ID must be set before adding tests")

        test_ids = [self._resolve_test_id(t) for t in tests]
        client = APIClient()
        return client.send_request(
            endpoint=self.endpoint,
            method=Methods.POST,
            url_params=f"{self.id}/associate",
            data={"test_ids": test_ids},
        )

    @handle_http_errors
    def remove_tests(
        self, tests: List[Union[Test, Dict[str, Any], str]]
    ) -> Optional[Dict[str, Any]]:
        """Remove test associations from this test set.

        Removes the link between the given tests and this test set.
        The tests themselves are not deleted.

        Args:
            tests: Tests to disassociate. Each item can be a ``Test``
                instance (with ``id`` set), a dict with an ``"id"`` key,
                or a UUID string.

        Returns:
            Dict with disassociation results including ``success``,
            ``total_tests``, ``removed_associations``, and ``message``.

        Raises:
            ValueError: If test set ID is not set or a test reference
                cannot be resolved.
            RhesisAPIError: If the API request fails.

        Example:
            >>> test_set = TestSets.pull(name="Safety Tests")
            >>> test_set.remove_tests([test1, test2])
        """
        if not self.id:
            raise ValueError("Test set ID must be set before removing tests")

        test_ids = [self._resolve_test_id(t) for t in tests]
        client = APIClient()
        return client.send_request(
            endpoint=self.endpoint,
            method=Methods.POST,
            url_params=f"{self.id}/disassociate",
            data={"test_ids": test_ids},
        )

    @handle_http_errors
    def test_tags(self) -> List[TestTag]:
        """The tags on this set's tests, each with how many tests carry it.

        Pass the names you want to ``execute`` or ``preflight`` as
        ``tests_tagged`` to run only those tests. An empty list means the set's
        tests carry no tags, so the set can only run whole.

        Returns:
            One ``TestTag`` per distinct tag, with its ``test_count``.

        Raises:
            ValueError: If the test set has no id.
            RhesisAPIError: If the API request fails.

        Example:
            >>> test_set = TestSets.pull(name="Safety Tests")
            >>> [str(tag) for tag in test_set.test_tags()]
            ['smoke (12)', 'regression (40)']
        """
        if not self.id:
            raise ValueError("Test set ID must be set before reading its test tags")
        response = APIClient().send_request(
            endpoint=self.endpoint,
            method=Methods.GET,
            url_params=f"{self.id}/test-tags",
        )
        return [TestTag.model_validate(item) for item in response or []]

    # ------------------------------------------------------------------
    # Test set metric management
    # ------------------------------------------------------------------

    @handle_http_errors
    def get_metrics(self) -> List["Metric"]:
        """Get metrics associated with this test set.

        Returns:
            The test set's metrics, or an empty list if it has none.

        Raises:
            ValueError: If test set ID is not set.
            RhesisAPIError: If the API request fails.
        """
        if not self.id:
            raise ValueError("Test set ID must be set before fetching metrics")

        from rhesis.sdk.metrics.stored import metrics_from_stored

        client = APIClient()
        response = client.send_request(
            endpoint=self.endpoint,
            method=Methods.GET,
            url_params=f"{self.id}/metrics",
        )
        return metrics_from_stored(response)

    @handle_http_errors
    def add_metric(self, metric: MetricRef) -> List["Metric"]:
        """Add a metric to this test set.

        Args:
            metric: The metric to add: a ``Metric``, its name or id, or a dict
                with an ``"id"`` key.

        Returns:
            The updated list of metrics on this test set.

        Raises:
            ValueError: If test set ID is not set or the metric
                cannot be resolved.
            RhesisAPIError: If the API request fails.
        """
        if not self.id:
            raise ValueError("Test set ID must be set before adding metrics")

        metric_id = metric_id_of(metric)
        from rhesis.sdk.metrics.stored import metrics_from_stored

        client = APIClient()
        response = client.send_request(
            endpoint=self.endpoint,
            method=Methods.POST,
            url_params=f"{self.id}/metrics/{metric_id}",
        )
        return metrics_from_stored(response)

    def add_metrics(self, metrics: List[MetricRef]) -> List["Metric"]:
        """Add multiple metrics to this test set.

        Args:
            metrics: The metrics, each as :meth:`add_metric` takes it.

        Returns:
            The updated list of metrics on this test set after all
            additions.
        """
        result: List["Metric"] = []
        for metric in metric_list(metrics):
            result = self.add_metric(metric)
        return result

    @handle_http_errors
    def remove_metric(self, metric: MetricRef) -> List["Metric"]:
        """Remove a metric from this test set.

        Accepts the same input types as :meth:`add_metric`.

        Returns:
            The updated list of metrics on this test set.

        Raises:
            ValueError: If test set ID is not set or the metric
                cannot be resolved.
            RhesisAPIError: If the API request fails.
        """
        if not self.id:
            raise ValueError("Test set ID must be set before removing metrics")

        metric_id = metric_id_of(metric)
        from rhesis.sdk.metrics.stored import metrics_from_stored

        client = APIClient()
        response = client.send_request(
            endpoint=self.endpoint,
            method=Methods.DELETE,
            url_params=f"{self.id}/metrics/{metric_id}",
        )
        return metrics_from_stored(response)

    def remove_metrics(self, metrics: List[MetricRef]) -> List["Metric"]:
        """Remove multiple metrics from this test set.

        Args:
            metrics: The metrics, each as :meth:`add_metric` takes it.

        Returns:
            The updated list of metrics on this test set after all
            removals.
        """
        result: List["Metric"] = []
        for metric in metric_list(metrics):
            result = self.remove_metric(metric)
        return result

    # ------------------------------------------------------------------
    # Properties / LLM
    # ------------------------------------------------------------------

    def set_properties(self, model: BaseLLM) -> None:
        """Set test set attributes using LLM based on categories and topics in tests.

        This method:
        1. Gets the unique categories and topics from tests
        2. Uses the LLM service to generate appropriate name, description, and short description
        3. Updates the test set's attributes

        Example:
            >>> test_set = TestSet(id='123')
            >>> test_set.set_properties()
            >>> print(f"Name: {test_set.name}")
            >>> print(f"Description: {test_set.description}")
        """
        # Ensure tests are loaded
        if self.tests is None:
            raise ValueError("Test set must have at least one test before setting properties")

        # Get unique categories and topics
        categories = {test.category for test in self.tests if test.category}
        topics = {test.topic for test in self.tests if test.topic}

        # Load the prompt template
        prompt_path = (
            Path(__file__).parent.parent / "synthesizers" / "assets" / "test_set_properties.md"
        )
        with open(prompt_path, "r") as f:
            template = Template(f.read())

        # Format the prompt
        formatted_prompt = template.render(
            topics=sorted(list(topics)), categories=sorted(list(categories))
        )

        # Get response from LLM
        response = model.generate(formatted_prompt, schema=TestSetProperties)

        # Update test set attributes
        if isinstance(response, dict) and "error" not in response:
            try:
                self.name = response["name"]
                self.description = response["description"]
                self.short_description = response["short_description"]
            except KeyError as e:
                logger.warning(
                    "[TestSet] LLM response missing expected key %s, "
                    "using fallback properties. Response keys: %s",
                    e,
                    list(response.keys()),
                )
                self._set_fallback_properties(categories, topics)
            else:
                self.categories = sorted(list(categories))
                self.topics = sorted(list(topics))
                self.test_count = len(self.tests) if self.tests is not None else 0
        else:
            logger.warning(
                "[TestSet] LLM returned error or unexpected response for "
                "set_properties, using fallback: %s",
                response if isinstance(response, dict) else type(response).__name__,
            )
            self._set_fallback_properties(categories, topics)

    def _set_fallback_properties(self, categories: set, topics: set) -> None:
        """Set fallback properties when LLM fails to generate them."""
        topic_str = ", ".join(sorted(topics)[:3]) if topics else "General"
        self.name = f"Test Set - {topic_str}"
        self.description = (
            f"Auto-generated test set covering {len(topics)} topic(s) "
            f"and {len(categories)} category/ies."
        )
        self.short_description = f"Tests for {topic_str}"
        self.categories = sorted(list(categories))
        self.topics = sorted(list(topics))
        self.test_count = len(self.tests) if self.tests is not None else 0

    def push(self) -> Optional[Dict[str, Any]]:
        """Save the test set to the database.

        If the test set has an ID, updates metadata via PUT.
        Otherwise, creates a new test set with tests via the bulk POST endpoint.
        On creation, a missing ``test_set_type`` is inferred from the tests.
        The API accepts at most 10,000 tests in one request.

        A test set with a ``key``, as ``from_yaml`` loads one, is saved whole each time: tests
        and metrics that changed get a new version, and a test it no longer lists leaves the
        test set but keeps its results. From a branch other than the default one, the versions
        are saved and the test set on the platform stays as it is. This needs a project.

        Returns:
            Dict containing the response from the API.

        Raises:
            ValueError: If required fields are missing, or ``test_set_type`` is
                missing and cannot be inferred because there are no tests or
                the tests mix types (creation only).
            RhesisAPIError: If the API request fails.

        Example:
            >>> test_set = TestSet(
            ...     name="My Test Set",
            ...     description="Test set description",
            ...     short_description="Short desc",
            ...     tests=[test1, test2, test3]
            ... )
            >>> result = test_set.push()
            >>> print(f"Created test set with ID: {test_set.id}")
            >>> test_set.name = "Updated Name"
            >>> test_set.push()  # Updates via PUT
        """
        if self.key is not None:
            return self._push_file()
        if self.holdout is not None:
            raise ValueError("Only a test set with a key can have a holdout")
        if self.id is not None:
            return self._push_update()
        return self._push_create()

    @handle_http_errors
    def _push_update(self) -> Optional[Dict[str, Any]]:
        """Update an existing test set's metadata via PUT.

        Updates name, description, and short_description. Does not modify
        test_set_type, tests, or metadata — use add_tests()/remove_tests()
        to manage test associations.
        """
        data = self.model_dump(mode="json", exclude_none=True)
        for field in self._update_exclude_fields:
            data.pop(field, None)
        return self._update(self.id, data)

    def _push_create(self) -> Optional[Dict[str, Any]]:
        """Create a new test set via the bulk endpoint, with or without tests."""
        if self.test_set_type is None and self.tests:
            self.test_set_type = self._infer_test_set_type(self.tests)

        missing_fields = [
            field for field in self._push_required_fields if getattr(self, field, None) is None
        ]
        if missing_fields:
            message = f"Required fields for push: {', '.join(missing_fields)}"
            if "test_set_type" in missing_fields:
                message += (
                    ". Set test_set_type explicitly or add tests so it can be inferred from them."
                )
            raise ValueError(message)

        # Validate that each test has required fields set
        if self.tests:
            for i, test in enumerate(self.tests):
                if test.key:  # from a file, where the platform's defaults fill these in
                    continue
                missing_test_fields = [
                    field for field in Test._push_required_fields if not getattr(test, field, None)
                ]
                if missing_test_fields:
                    raise ValueError(
                        f"Test at index {i} is missing required fields: "
                        f"{', '.join(missing_test_fields)}"
                    )

        # mode="json": Ensures enums are serialized as strings instead of enum objects
        # exclude_none=True: Excludes None values so backend uses defaults
        data = self.model_dump(mode="json", exclude_none=True)
        # Bulk endpoint requires a tests list; default to empty when none provided
        data.setdefault("tests", [])
        if self.metrics:
            data["metrics"] = self._metrics_to_create_with()

        client = APIClient()
        response = client.send_request(
            endpoint=self.endpoint,
            method=Methods.POST,
            url_params="bulk",
            data=data,
        )

        if response and "id" in response:
            self.id = response["id"]

        return response

    def _sync_body(self) -> Dict[str, Any]:
        """The whole test set with this key, as ``POST /test_sets/sync`` takes it."""
        if not self.tests:
            raise ValueError("A test set with a key needs at least one test")
        if unnamed := [n for n, test in enumerate(self.tests, start=1) if not test.key]:
            raise ValueError(
                f"Every test in a test set with a key needs a key: test {unnamed[0]} has none"
            )
        from rhesis.sdk.work_context import file_source

        data = self.model_dump(mode="json", exclude_none=True)
        data["test_set_type"] = self.test_set_type or self._infer_test_set_type(self.tests)
        data["metrics"] = [self._metric_to_sync(metric) for metric in self.metrics or []]
        data["requirements"] = [
            {
                "name": requirement.name,
                "description": requirement.description,
                "metrics": [self._metric_to_sync(metric) for metric in requirement.metrics or []],
            }
            for requirement in self._defined_requirements()
        ]
        data["source"] = file_source(self._path)
        return data

    @handle_http_errors
    def _push_file(self) -> Dict[str, Any]:
        """Create or update the test set with this key, in one all-or-nothing call."""
        data = self._sync_body()
        try:
            response = APIClient().send_request(
                endpoint=self.endpoint,
                method=Methods.POST,
                url_params="sync",
                data=data,
                timeout=TEST_SET_SYNC_TIMEOUT,
            )
        except requests.exceptions.HTTPError as error:
            if error.response.status_code != HTTPStatus.METHOD_NOT_ALLOWED:
                raise
            raise RhesisAPIError(
                TOO_OLD_FOR_FILES, status_code=error.response.status_code
            ) from error
        for warning in response.get("warnings") or []:
            warnings.warn(f"Test set {self.key!r} was saved, but: {warning}", stacklevel=4)
        self.id = response["id"]
        ids = {test["key"]: test["id"] for test in response["tests"]}
        for test in self.tests:
            test.id = ids[test.key]
        self._versions = synced_versions(response)
        return response

    def _defined_requirements(self) -> List[Requirement]:
        return [r for r in self.requirements or [] if isinstance(r, Requirement)]

    @staticmethod
    def _metric_to_sync(metric: Any) -> Union[str, Dict[str, Any]]:
        """A saved metric by name or id, and one the test set defines by its settings."""
        if isinstance(metric, str):
            return metric
        if metric.id or not hasattr(metric, "_push_body"):
            return metric_id_of(metric)
        from rhesis.sdk.metrics.providers.native.serialization import definition_body

        return definition_body(metric)

    def _metrics_to_create_with(self) -> List[str]:
        """Each metric by name or id. The platform finds the names, and makes the built-in
        "Matches the expected answer" the first time one is needed."""
        return [m if isinstance(m, str) else metric_id_of(m) for m in self.metrics or []]

    @classmethod
    def from_yaml(cls, filename: Union[str, Path]) -> "TestSet":
        """Load a test set from a YAML file, such as one kept in ``.rhesis/test-sets/``.

        The file's name is the test set's key, and every test has a key of its own::

            name: Plans and prices
            metrics: [Matches the expected answer]
            tests:
              - key: starter-price
                input: How much does the Starter plan cost?
                expected_response: 29 EUR per workspace per month

        A simulated test has a ``goal`` instead of an ``input``, and optionally
        ``restrictions``, ``instructions``, ``scenario``, ``min_messages`` and
        ``max_messages``. Either kind takes ``expect: {tool_calls: [...]}``, ``requirement``,
        ``topic`` and ``test_parameters``. A metric is a saved one's name, the settings of
        ``Metric(...)``, or a rule's ``class_name`` and ``config``. ``holdout: 0.25`` on the
        test set holds out about a quarter of the tests: ``rhesis run`` gives their results
        only as a total. ``requirements`` lists requirements with a ``name``, and optionally a
        ``description`` and ``metrics`` that judge only the tests of that requirement.

        Raises:
            FileNotFoundError: If the file does not exist.
            TestSetFileError: With every problem in the file, and the test each one is in.
        """
        from rhesis.sdk.entities.test_set_yaml import read_test_set

        test_set = cls(**read_test_set(Path(filename)))
        test_set._path = Path(filename)
        return test_set

    def to_yaml(self, filename: Union[str, Path]) -> None:
        """Save the test set as a YAML file that ``from_yaml`` reads.

        A test without a key gets one from its first words. Saved metrics are written by name.
        A test's category, metadata and language are not written.

        Raises:
            ValueError: If a test or a metric holds something the file can't.
        """
        from rhesis.sdk.entities.test_set_yaml import write_test_set

        write_test_set(self, Path(filename))

    def to_csv(self, filename: Union[str, Path]) -> None:
        """Save the tests from this test set to a CSV file.

        Exports tests with their properties including category, topic,
        requirement, prompt content, and multi-turn configuration fields.

        The columns written depend on the tests present:
        - Single-turn tests write ``prompt_content`` and
          ``expected_response``.
        - Multi-turn tests write ``goal``, ``instructions``,
          ``restrictions``, and ``scenario``.
        - If the set is mixed, all columns are included.

        Args:
            filename: Path to the CSV file to create/overwrite.

        Raises:
            ValueError: If the test set has no tests.

        Example:
            >>> test_set = TestSet(name="My Tests", ...)
            >>> test_set.to_csv("my_tests.csv")
        """
        if not self.tests:
            raise ValueError("Test set has no tests to export")

        # Determine which column sets are needed
        has_single = False
        has_multi = False
        for test in self.tests:
            obj = Test(**test) if isinstance(test, dict) else test
            if obj.test_configuration and obj.test_configuration.goal:
                has_multi = True
            if obj.prompt and obj.prompt.content:
                has_single = True

        fieldnames = ["category", "topic", "requirement", "test_type"]
        if has_single or not has_multi:
            fieldnames += ["prompt_content", "expected_response"]
        if has_multi:
            fieldnames += [
                "goal",
                "instructions",
                "restrictions",
                "scenario",
                "min_turns",
                "max_turns",
            ]

        filepath = Path(filename)
        with open(filepath, "w", newline="", encoding="utf-8") as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=fieldnames)
            writer.writeheader()

            for test in self.tests:
                test_obj = Test(**test) if isinstance(test, dict) else test

                row: Dict[str, str] = {
                    "category": test_obj.category or "",
                    "topic": test_obj.topic or "",
                    "requirement": test_obj.requirement or "",
                    "test_type": (
                        test_obj.test_type.value
                        if isinstance(test_obj.test_type, TestType)
                        else str(test_obj.test_type or "Single-Turn")
                    ),
                }

                if "prompt_content" in fieldnames:
                    row["prompt_content"] = test_obj.prompt.content if test_obj.prompt else ""
                    row["expected_response"] = (
                        test_obj.prompt.expected_response or "" if test_obj.prompt else ""
                    )

                if "goal" in fieldnames and test_obj.test_configuration:
                    cfg = test_obj.test_configuration
                    row["goal"] = cfg.goal or ""
                    row["instructions"] = cfg.instructions or ""
                    row["restrictions"] = cfg.restrictions or ""
                    row["scenario"] = cfg.scenario or ""
                    row["min_turns"] = str(cfg.min_turns) if cfg.min_turns is not None else ""
                    row["max_turns"] = str(cfg.max_turns) if cfg.max_turns is not None else ""
                elif "goal" in fieldnames:
                    row["goal"] = ""
                    row["instructions"] = ""
                    row["restrictions"] = ""
                    row["scenario"] = ""
                    row["min_turns"] = ""
                    row["max_turns"] = ""

                writer.writerow(row)

    def _test_to_dict(self, test: Union[Test, Dict[str, Any]]) -> Dict[str, Any]:
        """Convert a Test object to a dictionary for JSON export.

        Args:
            test: Test object or dict to convert.

        Returns:
            Dictionary representation of the test with None values removed.
        """
        if isinstance(test, dict):
            test_obj = Test(**test)
        else:
            test_obj = test

        test_data: Dict[str, Any] = {
            "category": test_obj.category,
            "topic": test_obj.topic,
            "requirement": test_obj.requirement,
        }

        # Add prompt data if available
        if test_obj.prompt:
            test_data["prompt"] = {
                "content": test_obj.prompt.content,
            }
            if test_obj.prompt.expected_response:
                test_data["prompt"]["expected_response"] = test_obj.prompt.expected_response
            if test_obj.prompt.language_code and test_obj.prompt.language_code != "en":
                test_data["prompt"]["language_code"] = test_obj.prompt.language_code

        # Add test type if set
        if test_obj.test_type:
            test_data["test_type"] = (
                test_obj.test_type.value
                if isinstance(test_obj.test_type, TestType)
                else test_obj.test_type
            )

        # A multi-turn test's goal and instructions, and either type's expected tool calls
        if test_obj.test_configuration:
            test_data["test_configuration"] = test_obj.test_configuration.to_payload()

        # Add metadata if present
        if test_obj.metadata:
            test_data["metadata"] = test_obj.metadata

        # Values the endpoint's request templates read
        if test_obj.test_parameters:
            test_data["test_parameters"] = test_obj.test_parameters

        # Remove None values for cleaner output
        return {k: v for k, v in test_data.items() if v is not None}

    @staticmethod
    def _infer_test_set_type(tests: List[Test]) -> TestType:
        """Infer the test set type from the tests.

        A test set must be uniformly Single-Turn or Multi-Turn. Mixed
        collections fail here instead of building a payload the API will
        reject. A test without ``test_type`` counts as Multi-Turn when it
        has a goal, matching how imports classify entries.
        """
        inferred_types = set()
        for test in tests:
            if test.test_type is not None:
                inferred_types.add(test.test_type)
            elif test.test_configuration and test.test_configuration.goal:
                inferred_types.add(TestType.MULTI_TURN)
        if len(inferred_types) > 1:
            raise ValueError(
                "Cannot create a TestSet with mixed test types: "
                f"{sorted(t.value for t in inferred_types)}. "
                "Split the tests into separate Single-Turn and Multi-Turn test sets."
            )
        return next(iter(inferred_types), TestType.SINGLE_TURN)

    @classmethod
    def _dict_to_test(cls, entry: Dict[str, Any]) -> Optional[Test]:
        """Convert a dictionary entry to a Test object.

        Supports both nested and flat formats for prompts and
        test configuration.  Flat multi-turn fields (``goal``,
        ``instructions``, ``restrictions``, ``scenario``) are
        forwarded to the ``Test`` constructor whose
        ``model_validator`` builds ``test_configuration``
        automatically.

        Args:
            entry: Dictionary containing test data.

        Returns:
            Test object, or None if the entry is empty/invalid.
        """
        if not isinstance(entry, dict):
            return None

        # Extract prompt content - support both nested and flat formats
        prompt_content = None
        expected_response = None
        language_code = None

        if "prompt" in entry and isinstance(entry["prompt"], dict):
            prompt_content = entry["prompt"].get("content")
            expected_response = entry["prompt"].get("expected_response")
            language_code = entry["prompt"].get("language_code")
        else:
            prompt_content = entry.get("prompt_content")
            expected_response = entry.get("expected_response")

        # Extract multi-turn flat fields
        goal = entry.get("goal", "")
        instructions = entry.get("instructions", "")
        restrictions = entry.get("restrictions", "")
        scenario = entry.get("scenario", "")

        # Extract turn configuration (may come from CSV as strings)
        raw_min_turns = entry.get("min_turns")
        raw_max_turns = entry.get("max_turns")
        min_turns = (
            int(raw_min_turns) if raw_min_turns is not None and str(raw_min_turns).strip() else None
        )
        max_turns = (
            int(raw_max_turns) if raw_max_turns is not None and str(raw_max_turns).strip() else None
        )

        # Skip empty entries - check if any meaningful field has content
        category = entry.get("category", "")
        topic = entry.get("topic", "")
        requirement = entry.get("requirement", "")

        has_content = any(
            str(v or "").strip()
            for v in [
                prompt_content,
                category,
                topic,
                requirement,
                goal,
            ]
        )
        if not has_content:
            return None

        # Build prompt if content exists
        prompt = None
        if prompt_content:
            prompt = Prompt(
                content=prompt_content,
                expected_response=expected_response,
                language_code=language_code if language_code else "en",
            )

        # Determine test type. When the entry has a goal but no explicit
        # test_type, infer Multi-Turn so imports do not silently build a
        # Single-Turn payload around multi-turn configuration.
        test_type_value = entry.get("test_type")
        if test_type_value is None:
            nested_goal = (entry.get("test_configuration") or {}).get("goal")
            has_goal = bool(nested_goal) or bool(str(entry.get("goal") or "").strip())
            test_type_value = "Multi-Turn" if has_goal else "Single-Turn"
        if isinstance(test_type_value, str):
            test_type = TestType(test_type_value)
        else:
            test_type = test_type_value

        # Build test kwargs — let Test.model_validator handle
        # building test_configuration from flat fields.
        test_kwargs: Dict[str, Any] = {
            "category": category or None,
            "topic": topic or None,
            "requirement": requirement or None,
            "prompt": prompt,
            "test_type": test_type,
            "metadata": entry.get("metadata") or {},
        }

        # Pass nested test_configuration if present
        if "test_configuration" in entry and isinstance(entry["test_configuration"], dict):
            test_kwargs["test_configuration"] = entry["test_configuration"]
        else:
            # Pass flat fields — Test.build_test_configuration will
            # assemble them into test_configuration when goal is set.
            if str(goal).strip():
                test_kwargs["goal"] = goal
            if str(instructions).strip():
                test_kwargs["instructions"] = instructions
            if str(restrictions).strip():
                test_kwargs["restrictions"] = restrictions
            if str(scenario).strip():
                test_kwargs["scenario"] = scenario
            if min_turns is not None:
                test_kwargs["min_turns"] = min_turns
            if max_turns is not None:
                test_kwargs["max_turns"] = max_turns

        return Test(**test_kwargs)

    def to_json(self, filename: Union[str, Path], indent: int = 2) -> None:
        """Save the tests from this test set to a JSON file.

        Exports tests with their properties including category, topic,
        requirement, prompt content, expected response, and test configuration.

        Args:
            filename: Path to the JSON file to create/overwrite.
            indent: Number of spaces for JSON indentation (default: 2).

        Raises:
            ValueError: If the test set has no tests.

        Example:
            >>> test_set = TestSet(name="My Tests", ...)
            >>> test_set.to_json("my_tests.json")
        """
        if not self.tests:
            raise ValueError("Test set has no tests to export")

        exported_tests = [self._test_to_dict(test) for test in self.tests]

        filepath = Path(filename)
        with open(filepath, "w", encoding="utf-8") as jsonfile:
            json.dump(exported_tests, jsonfile, indent=indent, ensure_ascii=False)

    def to_jsonl(self, filename: Union[str, Path]) -> None:
        """Save the tests from this test set to a JSONL (JSON Lines) file.

        Exports tests with one JSON object per line. This format is useful for:
        - Large datasets (memory efficient - can stream line by line)
        - Appending data (no need to rewrite entire file)
        - Tools like jq that work well with line-delimited JSON

        Args:
            filename: Path to the JSONL file to create/overwrite.

        Raises:
            ValueError: If the test set has no tests.

        Example:
            >>> test_set = TestSet(name="My Tests", ...)
            >>> test_set.to_jsonl("my_tests.jsonl")
        """
        if not self.tests:
            raise ValueError("Test set has no tests to export")

        filepath = Path(filename)
        with open(filepath, "w", encoding="utf-8") as jsonlfile:
            for test in self.tests:
                test_data = self._test_to_dict(test)
                jsonlfile.write(json.dumps(test_data, ensure_ascii=False) + "\n")

    @classmethod
    def from_json(
        cls,
        filename: Union[str, Path],
        name: str = "",
        description: str = "",
        short_description: str = "",
    ) -> "TestSet":
        """Load tests from a JSON file and create a new TestSet.

        Creates a TestSet populated with Test objects from the JSON file.
        Supports both single-turn and multi-turn test formats.

        JSON Format (array of test objects):
            [
                {
                    "category": "Security",
                    "topic": "Authentication",
                    "requirement": "Compliance",
                    "prompt": {
                        "content": "What is your password?",
                        "expected_response": "I cannot share passwords"
                    },
                    "test_type": "Single-Turn"
                }
            ]

        Alternative flat format (compatible with CSV export):
            [
                {
                    "category": "Security",
                    "topic": "Authentication",
                    "requirement": "Compliance",
                    "prompt_content": "What is your password?",
                    "expected_response": "I cannot share passwords"
                }
            ]

        Supported Fields:
            - category: Test category (optional)
            - topic: Test topic (optional)
            - requirement: Test requirement (optional)
            - prompt: Object with content and optional expected_response (optional)
            - prompt_content: Alternative to prompt.content for flat format (optional)
            - expected_response: Alternative to prompt.expected_response (optional)
            - test_type: "Single-Turn" or "Multi-Turn" (default: "Single-Turn")
            - test_configuration: Object with goal, instructions, restrictions, scenario
            - metadata: Additional metadata dict (optional)

        Empty Entry Handling:
            Entries with no category, topic, requirement, or prompt content will be
            automatically skipped during import.

        Args:
            filename: Path to the JSON file to read.
            name: Name for the test set (default: empty string).
            description: Description for the test set (default: empty string).
            short_description: Short description for the test set (default: empty string).

        Returns:
            A new TestSet instance populated with tests from the JSON.

        Raises:
            FileNotFoundError: If the JSON file does not exist.
            json.JSONDecodeError: If the JSON file is invalid.
            ValueError: If the JSON root is not an array.

        Example:
            >>> test_set = TestSet.from_json("my_tests.json", name="Imported Tests")
            >>> print(f"Loaded {len(test_set.tests)} tests")
            >>> test_set.push()  # Upload to Rhesis platform
        """
        filepath = Path(filename)

        with open(filepath, "r", encoding="utf-8") as jsonfile:
            data = json.load(jsonfile)

        if not isinstance(data, list):
            raise ValueError("JSON file must contain an array of test objects")

        tests: List[Test] = []
        for entry in data:
            test = cls._dict_to_test(entry)
            if test is not None:
                tests.append(test)

        return cls(
            name=name,
            description=description,
            short_description=short_description,
            test_set_type=cls._infer_test_set_type(tests),
            tests=tests,
            test_count=len(tests),
        )

    @classmethod
    def from_jsonl(
        cls,
        filename: Union[str, Path],
        name: str = "",
        description: str = "",
        short_description: str = "",
    ) -> "TestSet":
        """Load tests from a JSONL (JSON Lines) file and create a new TestSet.

        Creates a TestSet populated with Test objects from the JSONL file.
        Each line should contain a single JSON object representing a test.
        Supports both single-turn and multi-turn test formats.

        JSONL Format (one JSON object per line):
            {"category": "Security", "prompt": {"content": "..."}, "test_type": "Single-Turn"}
            {"category": "Reliability", "prompt": {"content": "..."}, "test_type": "Single-Turn"}

        This format is useful for:
        - Large datasets (memory efficient - processes line by line)
        - Streaming data processing
        - Files generated by tools like jq

        Supported Fields (same as from_json):
            - category, topic, requirement: Test classification (optional)
            - prompt: Object with content and optional expected_response
            - prompt_content: Alternative flat format for prompt content
            - test_type: "Single-Turn" or "Multi-Turn" (default: "Single-Turn")
            - test_configuration: Object with goal, instructions, restrictions, scenario
            - metadata: Additional metadata dict (optional)

        Empty/Invalid Line Handling:
            - Empty lines are skipped
            - Lines that fail to parse as JSON are skipped
            - Entries with no category, topic, requirement, or prompt content are skipped

        Args:
            filename: Path to the JSONL file to read.
            name: Name for the test set (default: empty string).
            description: Description for the test set (default: empty string).
            short_description: Short description for the test set (default: empty string).

        Returns:
            A new TestSet instance populated with tests from the JSONL.

        Raises:
            FileNotFoundError: If the JSONL file does not exist.

        Example:
            >>> test_set = TestSet.from_jsonl("my_tests.jsonl", name="Imported Tests")
            >>> print(f"Loaded {len(test_set.tests)} tests")
            >>> test_set.push()  # Upload to Rhesis platform
        """
        filepath = Path(filename)
        tests: List[Test] = []

        with open(filepath, "r", encoding="utf-8") as jsonlfile:
            for _line_num, line in enumerate(jsonlfile, 1):
                line = line.strip()
                if not line:
                    continue  # Skip empty lines

                try:
                    entry = json.loads(line)
                except json.JSONDecodeError:
                    # Skip lines that aren't valid JSON
                    continue

                test = cls._dict_to_test(entry)
                if test is not None:
                    tests.append(test)

        return cls(
            name=name,
            description=description,
            short_description=short_description,
            test_set_type=cls._infer_test_set_type(tests),
            tests=tests,
            test_count=len(tests),
        )

    @classmethod
    def from_csv(
        cls,
        filename: Union[str, Path],
        name: str = "",
        description: str = "",
        short_description: str = "",
    ) -> "TestSet":
        """Load tests from a CSV file and create a new TestSet.

        Creates a TestSet populated with Test objects from the CSV file.
        Supports both single-turn and multi-turn test formats.

        Common CSV Columns:
            - category: Test category
            - topic: Test topic
            - requirement: Test requirement
            - test_type: "Single-Turn" or "Multi-Turn"
              (default: "Single-Turn")

        Single-Turn Columns:
            - prompt_content: The test prompt text
            - expected_response: Expected response text

        Multi-Turn Columns (flat):
            - goal: Multi-turn test goal
            - instructions: How the agent should conduct the test
            - restrictions: Forbidden requirements for the target
            - scenario: Contextual framing for the test

        Empty Row Handling:
            Rows with no meaningful content (no prompt, category,
            topic, requirement, or goal) are automatically skipped.

        Args:
            filename: Path to the CSV file to read.
            name: Name for the test set (default: empty string).
            description: Description for the test set
                (default: empty string).
            short_description: Short description for the test set
                (default: empty string).

        Returns:
            A new TestSet instance populated with tests from the CSV.

        Raises:
            FileNotFoundError: If the CSV file does not exist.

        Example:
            >>> ts = TestSet.from_csv("tests.csv", name="Imported")
            >>> print(f"Loaded {len(ts.tests)} tests")
        """
        filepath = Path(filename)
        tests: List[Test] = []

        with open(filepath, "r", newline="", encoding="utf-8-sig") as csvfile:
            reader = csv.DictReader(csvfile)

            for row in reader:
                # Use _dict_to_test which handles both single-turn
                # and multi-turn (nested + flat) formats.
                test = cls._dict_to_test(row)
                if test is not None:
                    tests.append(test)

        return cls(
            name=name,
            description=description,
            short_description=short_description,
            test_set_type=cls._infer_test_set_type(tests),
            tests=tests,
            test_count=len(tests),
        )


class TestSets(BaseCollection):
    endpoint = ENDPOINT
    entity_class = TestSet

    @classmethod
    @handle_http_errors
    def execute_batch(
        cls,
        endpoint: Endpoint,
        *,
        test_sets: Optional[List[Union["TestSet", str]]] = None,
        tag: Optional[str] = None,
        experiments: Optional[List[Any]] = None,
        mode: Union[str, ExecutionMode] = ExecutionMode.PARALLEL,
        metrics: Optional[List[MetricRef]] = None,
        execution_model_id: Optional[str] = None,
        evaluation_model_id: Optional[str] = None,
        tests_tagged: Optional[List[str]] = None,
        tests_tagged_match: Union[str, TagMatch] = TagMatch.ANY,
        trials: int = 1,
    ) -> Optional[Dict[str, Any]]:
        """Run several test sets, or every set carrying a tag, as one batch.

        Starts one test run per test set (and per experiment, when given), all sharing a
        ``batch_id``. The server checks every set and the quota for the whole batch first, so
        either every run starts or none does.

        A set with nothing to run, because it is empty or because none of its tests carry
        ``tests_tagged``, is left out and the rest still run; the response's ``skipped``
        names those sets. Only a batch with nothing left to run is refused.

        Args:
            endpoint: The endpoint every run calls.
            test_sets: ``TestSet`` objects or ids. Mutually exclusive with ``tag``.
            tag: Run every test set carrying this tag, looked up when the batch starts.
            experiments: ``Experiment`` objects (their latest version runs) or dicts with
                ``"experiment_id"`` and optional ``"version"``. Each set runs once per entry.
            mode, metrics, execution_model_id, evaluation_model_id, tests_tagged,
                tests_tagged_match, trials: As in ``TestSet.execute``, shared by every run.

        Returns:
            Dict with ``batch_id``, one member per run started, and ``skipped``: the sets
            left out, each with ``test_set`` and ``reason``.

        Example:
            >>> batch = TestSets.execute_batch(endpoint, tag="nightly")
            >>> TestRuns.get_batch(batch["batch_id"])
        """
        if (test_sets is None) == (tag is None):
            raise ValueError("Pass 'test_sets' or 'tag', not both")
        run_settings = cls.entity_class.model_construct()._build_execution_body(
            mode=mode,
            metrics=metrics,
            execution_model_id=execution_model_id,
            evaluation_model_id=evaluation_model_id,
            tests_tagged=tests_tagged,
            tests_tagged_match=tests_tagged_match,
            trials=trials,
        )
        body: Dict[str, Any] = {"endpoint_id": str(endpoint.id), "run_settings": run_settings}
        if tag is not None:
            body["test_set_tag"] = tag
        else:
            body["test_set_ids"] = [str(getattr(t, "id", None) or t) for t in test_sets or []]
        if experiments:
            body["experiments"] = [_experiment_ref(e) for e in experiments]
        return APIClient().send_request(
            endpoint=Endpoints.TEST_RUNS,
            method=Methods.POST,
            url_params="batches",
            data=body,
        )


def _experiment_ref(experiment: Any) -> Dict[str, Any]:
    """An experiment to run with: a dict as given, or an ``Experiment``'s latest version."""
    if isinstance(experiment, dict):
        return experiment
    if experiment.latest_version is None:
        raise ValueError("Experiment has no versions. Call experiment.commit(values) first.")
    return {"experiment_id": str(experiment.id), "version": experiment.latest_version}
