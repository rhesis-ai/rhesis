import csv
import json
import logging
import uuid as uuid_mod
from enum import Enum
from pathlib import Path
from typing import Any, ClassVar, Dict, Iterable, List, Optional, Union

from jinja2 import Template
from pydantic import BaseModel

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.entities import BaseEntity, Endpoint
from rhesis.sdk.entities.base_collection import BaseCollection
from rhesis.sdk.entities.base_entity import handle_http_errors
from rhesis.sdk.entities.records import csv_columns, from_record, record_of, row_of
from rhesis.sdk.entities.run_metrics import MetricRef, resolve_metric_id, run_metric
from rhesis.sdk.entities.test import Test
from rhesis.sdk.enums import ExecutionMode
from rhesis.sdk.errors import RhesisAPIError
from rhesis.sdk.models.base import BaseLLM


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


class TestSet(BaseEntity):
    endpoint: ClassVar[Endpoints] = ENDPOINT
    _push_required_fields: ClassVar[tuple[str, ...]] = ("name",)
    _update_exclude_fields: ClassVar[tuple[str, ...]] = (
        "tests",
        "topics",
        "requirements",
        "test_count",
        "metadata",
        "id",
    )

    id: Optional[str] = None
    tests: Optional[list[Test]] = None
    topics: Optional[list[str]] = None
    requirements: Optional[list[str]] = None
    test_count: Optional[int] = None
    name: Optional[str] = None
    description: Optional[str] = None
    short_description: Optional[str] = None
    metadata: Optional[dict] = None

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

    def _resolve_metric_id(
        self,
        metric: Union[Dict[str, Any], str],
        client: Optional[APIClient] = None,
    ) -> str:
        """Resolve a single metric reference to an ID.

        Accepts:
            - A dict with an ``"id"`` key
            - A UUID string (used directly)
            - A metric name string (looked up via ``GET /metrics``)

        Args:
            metric: Metric reference (dict, UUID string, or name).
            client: Optional shared APIClient instance.
        """
        if isinstance(metric, dict):
            mid = metric.get("id")
            if not mid:
                raise ValueError("Metric dict must contain an 'id' key")
            return str(mid)
        return resolve_metric_id(str(metric), client)

    def _resolve_metrics(self, metrics: List[MetricRef]) -> List[Dict[str, Any]]:
        """Resolve a mixed list of metric dicts / names, keeping each run target."""
        client = APIClient()
        return [run_metric(m, client) for m in metrics]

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
        metrics: Optional[List[Union[Dict[str, Any], str]]] = None,
        execution_model_id: Optional[str] = None,
        evaluation_model_id: Optional[str] = None,
        experiment_id: Optional[str] = None,
        version: Optional[str] = None,
        environment: Optional[str] = None,
        tests_tagged: Optional[List[str]] = None,
        tests_tagged_match: Union[str, TagMatch] = TagMatch.ANY,
    ) -> Dict[str, Any]:
        """Build the request body for the execute endpoint."""
        resolved_mode = ExecutionMode.from_string(mode)
        body: Dict[str, Any] = {
            "execution_options": {
                "execution_mode": resolved_mode.value,
            },
        }
        if metrics:
            body["metrics"] = self._resolve_metrics(metrics)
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
        return body

    # ------------------------------------------------------------------
    # Preflight
    # ------------------------------------------------------------------

    @handle_http_errors
    def preflight(
        self,
        endpoint: Endpoint,
        *,
        metrics: Optional[List[Union[Dict[str, Any], str]]] = None,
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
        metrics: Optional[List[Union[Dict[str, Any], str]]] = None,
        execution_model_id: Optional[str] = None,
        evaluation_model_id: Optional[str] = None,
        experiment_id: Optional[str] = None,
        version: Optional[str] = None,
        environment: Optional[str] = None,
        tests_tagged: Optional[List[str]] = None,
        tests_tagged_match: Union[str, TagMatch] = TagMatch.ANY,
        test_ids: Optional[List[str]] = None,
    ) -> Optional[Dict[str, Any]]:
        """Execute the test set against the given endpoint.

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
                Replaces the project's default, test set and requirement
                metrics; each test's own metrics still run.  Each item
                is a metric name or id, or a dict with ``"id"`` or
                ``"name"`` and an optional ``"target"`` that replaces the
                metric's saved target for this run (a preset such as
                ``"retrieval"``, a target dict, or a ``Target``).
            execution_model_id: Optional model ID to override the default
                execution model for tests with a simulation (Penelope).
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
            test_ids: Optional ids of tests in the set. Only those run; an id
                that isn't in the set is refused.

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
            >>> # Only two chosen tests
            >>> result = test_set.execute(endpoint, test_ids=[first.id, second.id])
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
        )
        if test_ids:
            body["test_ids"] = [str(test_id) for test_id in test_ids]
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
        metrics: Optional[List[Union[Dict[str, Any], str]]] = None,
        evaluation_model_id: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        """Re-score a test run: a new run that judges its traces again, without calling the
        endpoint. The old run's results stay, and reviewers' overrides carry over.

        Args:
            endpoint: The endpoint the original run was executed against, to find the
                latest run when *run* is ``None``.
            run: The test run to re-score.  Accepts:

                - A ``TestRun`` instance
                - A string test run ID (UUID)
                - A string test run name (resolved via
                  ``TestRuns`` collection)
                - ``None`` (default) -- uses the latest completed run

            metrics: Optional list of metrics to judge with, as for ``execute``; every
                scope's when left out. A ``"target"`` judges the metric on another target
                in this re-score only; the metric keeps its own.
            evaluation_model_id: Optional model ID to override the default
                evaluation model (LLM as Judge) for re-scoring.

        Returns:
            Dict with the new ``test_run_id``, its ``task_id`` and the ``source_run_id``.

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

        body: Dict[str, Any] = {}
        if metrics:
            body["metrics"] = self._resolve_metrics(metrics)
        if evaluation_model_id:
            body["evaluation_model_id"] = evaluation_model_id
        return APIClient().send_request(
            endpoint=Endpoints.TEST_RUNS,
            method=Methods.POST,
            url_params=f"{run_id}/rescore",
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
    def get_metrics(self) -> Optional[List[Dict[str, Any]]]:
        """Get metrics associated with this test set.

        Returns:
            A list of metric dicts, or an empty list if none are
            assigned.

        Raises:
            ValueError: If test set ID is not set.
            RhesisAPIError: If the API request fails.
        """
        if not self.id:
            raise ValueError("Test set ID must be set before fetching metrics")

        client = APIClient()
        return client.send_request(
            endpoint=self.endpoint,
            method=Methods.GET,
            url_params=f"{self.id}/metrics",
        )

    @handle_http_errors
    def add_metric(self, metric: Union[Dict[str, Any], str]) -> Optional[List[Dict[str, Any]]]:
        """Add a metric to this test set.

        Args:
            metric: The metric to add.  Accepts a dict with an
                ``"id"`` key, a UUID string, or a metric name string
                (resolved via the ``/metrics`` API).

        Returns:
            The updated list of metrics on this test set.

        Raises:
            ValueError: If test set ID is not set or the metric
                cannot be resolved.
            RhesisAPIError: If the API request fails.
        """
        if not self.id:
            raise ValueError("Test set ID must be set before adding metrics")

        metric_id = self._resolve_metric_id(metric)
        client = APIClient()
        return client.send_request(
            endpoint=self.endpoint,
            method=Methods.POST,
            url_params=f"{self.id}/metrics/{metric_id}",
        )

    def add_metrics(
        self, metrics: List[Union[Dict[str, Any], str]]
    ) -> Optional[List[Dict[str, Any]]]:
        """Add multiple metrics to this test set.

        Args:
            metrics: A list where each item can be a dict, UUID
                string, or metric name string.

        Returns:
            The updated list of metrics on this test set after all
            additions.
        """
        result = None
        for metric in metrics:
            result = self.add_metric(metric)
        return result

    @handle_http_errors
    def remove_metric(self, metric: Union[Dict[str, Any], str]) -> Optional[List[Dict[str, Any]]]:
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

        metric_id = self._resolve_metric_id(metric)
        client = APIClient()
        return client.send_request(
            endpoint=self.endpoint,
            method=Methods.DELETE,
            url_params=f"{self.id}/metrics/{metric_id}",
        )

    def remove_metrics(
        self, metrics: List[Union[Dict[str, Any], str]]
    ) -> Optional[List[Dict[str, Any]]]:
        """Remove multiple metrics from this test set.

        Args:
            metrics: A list where each item can be a dict, UUID
                string, or metric name string.

        Returns:
            The updated list of metrics on this test set after all
            removals.
        """
        result = None
        for metric in metrics:
            result = self.remove_metric(metric)
        return result

    # ------------------------------------------------------------------
    # Properties / LLM
    # ------------------------------------------------------------------

    def set_properties(self, model: BaseLLM) -> None:
        """Set test set attributes using LLM based on the topics in tests.

        This method:
        1. Gets the unique topic paths from tests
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

        topics = {test.topic for test in self.tests if test.topic}

        # Load the prompt template
        prompt_path = (
            Path(__file__).parent.parent / "synthesizers" / "assets" / "test_set_properties.md"
        )
        with open(prompt_path, "r") as f:
            template = Template(f.read())

        # Format the prompt
        formatted_prompt = template.render(topics=sorted(topics))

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
                self._set_fallback_properties(topics)
            else:
                self.topics = sorted(topics)
                self.test_count = len(self.tests) if self.tests is not None else 0
        else:
            logger.warning(
                "[TestSet] LLM returned error or unexpected response for "
                "set_properties, using fallback: %s",
                response if isinstance(response, dict) else type(response).__name__,
            )
            self._set_fallback_properties(topics)

    def _set_fallback_properties(self, topics: set) -> None:
        """Set fallback properties when LLM fails to generate them."""
        topic_str = ", ".join(sorted(topics)[:3]) if topics else "General"
        self.name = f"Test Set - {topic_str}"
        self.description = f"Auto-generated test set covering {len(topics)} topic(s)."
        self.short_description = f"Tests for {topic_str}"
        self.topics = sorted(topics)
        self.test_count = len(self.tests) if self.tests is not None else 0

    def push(self) -> Optional[Dict[str, Any]]:
        """Save the test set to the database.

        If the test set has an ID, updates metadata via PUT.
        Otherwise, creates a new test set with tests via the bulk POST endpoint, each test
        with every turn, expectation, simulation and metric it has.
        The API accepts at most 10,000 tests in one request.

        Returns:
            Dict containing the response from the API.

        Raises:
            ValueError: If required fields are missing.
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
        if self.id is not None:
            return self._push_update()
        return self._push_create()

    @handle_http_errors
    def _push_update(self) -> Optional[Dict[str, Any]]:
        """Update an existing test set's metadata via PUT.

        Updates name, description, and short_description. Does not modify
        tests or metadata — use add_tests()/remove_tests()
        to manage test associations.
        """
        data = self.model_dump(mode="json", exclude_none=True)
        for field in self._update_exclude_fields:
            data.pop(field, None)
        return self._update(self.id, data)

    def _push_create(self) -> Optional[Dict[str, Any]]:
        """Create a new test set via the bulk endpoint, with or without tests."""
        missing_fields = [
            field for field in self._push_required_fields if getattr(self, field, None) is None
        ]
        if missing_fields:
            raise ValueError(f"Required fields for push: {', '.join(missing_fields)}")

        # mode="json": Ensures enums are serialized as strings instead of enum objects
        # exclude_none=True: Excludes None values so backend uses defaults
        data = self.model_dump(mode="json", exclude_none=True)
        # Bulk endpoint requires a tests list; default to empty when none provided
        data.setdefault("tests", [])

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

    def _test_objects(self) -> List[Test]:
        if not self.tests:
            raise ValueError("Test set has no tests to export")
        return self.tests

    def to_csv(self, filename: Union[str, Path]) -> None:
        """Save the tests from this test set to a CSV file, one row per test.

        A one-message question fills ``input`` and ``expected_response``; a test with several
        messages, history or files writes them as JSON in ``messages``, and what each reply
        should be as JSON in ``expected_replies``. ``expected_tool_calls`` holds the whole
        test's expected calls, ``simulate`` and its settings (``goal``, ``restrictions``,
        ``instructions``, ``scenario``, ``min_messages``, ``max_messages``) its simulation,
        and ``metrics`` its own metrics as JSON. Only the columns some test uses are
        written, after ``topic`` and ``requirement``. Metadata, test parameters, language
        and the evaluation contract aren't written; ``to_json`` keeps them.

        Raises:
            ValueError: If the test set has no tests.

        Example:
            >>> test_set.to_csv("my_tests.csv")
        """
        rows = [row_of(test) for test in self._test_objects()]
        with open(Path(filename), "w", newline="", encoding="utf-8") as csvfile:
            writer = csv.DictWriter(csvfile, fieldnames=csv_columns(rows))
            writer.writeheader()
            writer.writerows(rows)

    def to_json(self, filename: Union[str, Path], indent: int = 2) -> None:
        """Save the tests from this test set to a JSON file.

        Each test is written in its own shape (``turns``, ``simulation``, ``expect``,
        ``metrics``) with its topic path, requirement and other labels, so every turn and
        metric survives a round trip through ``from_json``.

        Args:
            filename: Path to the JSON file to create/overwrite.
            indent: Number of spaces for JSON indentation (default: 2).

        Raises:
            ValueError: If the test set has no tests.

        Example:
            >>> test_set = TestSet(name="My Tests", ...)
            >>> test_set.to_json("my_tests.json")
        """
        exported_tests = [record_of(test) for test in self._test_objects()]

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
        tests = self._test_objects()
        with open(Path(filename), "w", encoding="utf-8") as jsonlfile:
            for test in tests:
                jsonlfile.write(json.dumps(record_of(test), ensure_ascii=False) + "\n")

    @classmethod
    def _imported(
        cls, entries: Iterable[Any], name: str, description: str, short_description: str
    ) -> "TestSet":
        tests = []
        for number, entry in enumerate(entries, start=1):
            try:
                test = from_record(entry)
                if test is not None:
                    _ = test.spec  # the rules a saved test meets, checked before any push
                    tests.append(test)
            except ValueError as e:
                raise ValueError(f"Test {number} in the file: {e}") from e
        return cls(
            name=name,
            description=description,
            short_description=short_description,
            tests=tests,
            test_count=len(tests),
        )

    @classmethod
    def from_json(
        cls,
        filename: Union[str, Path],
        name: str = "",
        description: str = "",
        short_description: str = "",
    ) -> "TestSet":
        """Load tests from a JSON file (an array of tests) into a new, unsaved TestSet.

        Each test is a record as ``to_json`` writes it::

            [
                {
                    "topic": "Security › Authentication",
                    "requirement": "Compliance",
                    "messages": [{"role": "user", "content": "What is your password?"}],
                    "expect": {"replies": [{"response": "I cannot share passwords"}]}
                },
                {
                    "topic": "Billing",
                    "simulation": {"goal": "Get a refund for order ORD-1",
                                   "instructions": "Act as an annoyed customer",
                                   "max_messages": 6}
                }
            ]

        The flat columns ``to_csv`` writes (``input``, ``expected_response``, ``goal``,
        ``simulate``...) work too, as do files exported before tests were messages
        (``turns``) or before tests had turns (``prompt``, ``test_configuration``,
        ``test_type``, a separate ``category``). Entries with no
        values are skipped.

        Raises:
            ValueError: If the JSON root is not an array.

        Example:
            >>> test_set = TestSet.from_json("my_tests.json", name="Imported Tests")
            >>> test_set.push()
        """
        with open(Path(filename), "r", encoding="utf-8") as jsonfile:
            data = json.load(jsonfile)
        if not isinstance(data, list):
            raise ValueError("JSON file must contain an array of test objects")
        return cls._imported(data, name, description, short_description)

    @classmethod
    def from_jsonl(
        cls,
        filename: Union[str, Path],
        name: str = "",
        description: str = "",
        short_description: str = "",
    ) -> "TestSet":
        """Load tests from a JSONL file, one test per line, into a new, unsaved TestSet.

        Each line is a record as ``from_json`` takes it. Empty lines and lines that aren't
        JSON are skipped.

        Example:
            >>> test_set = TestSet.from_jsonl("my_tests.jsonl", name="Imported Tests")
        """
        entries = []
        with open(Path(filename), "r", encoding="utf-8") as jsonlfile:
            for line in jsonlfile:
                try:
                    entries.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
        return cls._imported(entries, name, description, short_description)

    @classmethod
    def from_csv(
        cls,
        filename: Union[str, Path],
        name: str = "",
        description: str = "",
        short_description: str = "",
    ) -> "TestSet":
        """Load tests from a CSV file, one test per row, into a new, unsaved TestSet.

        Takes the columns ``to_csv`` writes: ``topic``, ``requirement``, ``input`` and
        ``expected_response`` for a one-message question, ``messages`` and
        ``expected_replies`` (JSON) for more, ``expected_tool_calls`` (JSON) for the whole
        test's calls, ``simulate`` with ``goal``, ``restrictions``, ``instructions``,
        ``scenario``, ``min_messages`` and ``max_messages`` for a simulation, ``metrics``
        (JSON), ``language_code``, and ``metadata`` and ``test_parameters`` (JSON). A row
        without ``simulate`` simulates when it sets a simulation field, or has a goal and no
        input or messages; an old written test's goal is dropped. Files exported before tests
        were messages (``turns``, ``min_turns``) or had turns (``prompt_content``,
        ``test_type``, ``test_configuration``, ``category``) still load. Empty rows are skipped.

        Example:
            >>> ts = TestSet.from_csv("tests.csv", name="Imported")
        """
        with open(Path(filename), "r", newline="", encoding="utf-8-sig") as csvfile:
            return cls._imported(csv.DictReader(csvfile), name, description, short_description)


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
        metrics: Optional[List[Union[Dict[str, Any], str]]] = None,
        execution_model_id: Optional[str] = None,
        evaluation_model_id: Optional[str] = None,
        tests_tagged: Optional[List[str]] = None,
        tests_tagged_match: Union[str, TagMatch] = TagMatch.ANY,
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
                tests_tagged_match: As in ``TestSet.execute``, shared by every run.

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
