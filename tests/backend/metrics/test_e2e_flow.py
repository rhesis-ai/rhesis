"""One test of a run, from the stored rows to its stored result.

The endpoint's answer and the judge's model are faked. Loading, scoring and saving are real,
so a metric row is turned into a judge, and its verdict is read back from the database.
"""

from unittest.mock import AsyncMock, patch

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.constants import MetricType
from rhesis.backend.app.crud.metric import add_requirement_to_metric
from rhesis.backend.app.services.run_models import RunModels
from rhesis.backend.app.utils.crud_utils import get_or_create_type_lookup
from rhesis.backend.jobs.execution.batch.context import prefetch_execution_context
from rhesis.backend.jobs.execution.batch.evaluation import score
from rhesis.backend.jobs.execution.batch.invocation import get_output
from rhesis.backend.jobs.execution.batch.persist import persist_result
from rhesis.backend.jobs.execution.batch.runner import build_evaluator
from rhesis.sdk.models.base import BaseLLM

INVOKE = "rhesis.backend.app.services.endpoint.EndpointService.invoke_endpoint"


class _JudgeModel(BaseLLM):
    """Gives every answer the same score, or fails."""

    def __init__(self, score=8, error=None):
        super().__init__("fake/judge")
        self.score, self.error = score, error

    def load_model(self, *args, **kwargs):
        return self

    def generate(self, *args, **kwargs):
        if self.error:
            raise self.error
        return {"score": self.score, "reason": "because"}

    async def a_generate(self, *args, **kwargs):
        return self.generate()

    def generate_batch(self, *args, **kwargs):
        raise NotImplementedError


@pytest.fixture
def forbid_implicit_lazy_loads():
    """Off here: a worker reads ``Metric.backend_type`` lazily while its session is open."""


@pytest.fixture
def add_metric(test_db, test_org_id, authenticated_user_id, db_test_with_prompt):
    """Adds a judge to the test's requirement."""
    own = {"organization_id": test_org_id, "user_id": authenticated_user_id}
    requirement = models.Requirement(name="Answers well", **own)
    test_db.add(requirement)
    test_db.flush()
    db_test_with_prompt.requirement_id = requirement.id

    def lookup(type_name, value):
        return get_or_create_type_lookup(
            test_db, type_name, value, test_org_id, authenticated_user_id
        ).id

    def add(name):
        metric = models.Metric(
            name=name,
            class_name="Judge",
            score_type="numeric",
            min_score=0,
            max_score=10,
            threshold=7,
            threshold_operator=">=",
            evaluation_prompt="Evaluate the response quality",
            backend_type_id=lookup("BackendType", "rhesis"),
            metric_type_id=lookup("MetricType", MetricType.JUDGE),
            **own,
        )
        test_db.add(metric)
        test_db.flush()
        add_requirement_to_metric(
            test_db, metric.id, requirement.id, authenticated_user_id, test_org_id
        )

    return add


@pytest.fixture
def run_test(
    test_db, db_test_with_prompt, db_test_set, db_endpoint, db_test_configuration, db_test_run
):
    """Runs the test and returns its stored result."""
    db_test_configuration.test_set_id = db_test_set.id
    db_test_configuration.project_id = db_endpoint.project_id
    test_db.commit()
    test_id, run_id = str(db_test_with_prompt.id), db_test_run.id

    async def run(answer, model=None):
        with patch(
            "rhesis.backend.jobs.execution.batch.context.resolve_run_models",
            return_value=RunModels(evaluation=model or _JudgeModel()),
        ):
            ctx = prefetch_execution_context(
                test_db, db_test_configuration, db_test_run, [db_test_with_prompt]
            )
        data = ctx.test_data[test_id]
        with patch(INVOKE, AsyncMock(return_value=answer)):
            output = await get_output(ctx, data["test"], test_id, data["prompt_content"])
        metrics = await score(
            ctx,
            build_evaluator(ctx),
            data["test"],
            test_id,
            output,
            data["prompt_content"],
            data["expected_response"],
        )
        persist_result(
            ctx,
            test_id,
            data["test"],
            output.response,
            metrics,
            output.traces,
            output.execution_time,
            is_multi_turn=False,
            db=test_db,
        )
        return (
            test_db.query(models.TestResult).filter(models.TestResult.test_run_id == run_id).one()
        )

    return run


class TestOneTestOfARun:
    @pytest.mark.asyncio
    async def test_every_metric_of_the_requirement_is_scored_and_stored(
        self, add_metric, run_test, db_test_with_prompt
    ):
        add_metric("Accuracy")
        add_metric("Tone")

        result = await run_test({"output": "The answer is 4"})

        assert result.test_id == db_test_with_prompt.id
        assert result.prompt_id == db_test_with_prompt.prompt_id
        assert result.test_output["output"] == "The answer is 4"
        assert (result.execution, result.verdict) == ("ok", "pass")
        metrics = result.test_metrics["metrics"]
        assert set(metrics) == {"Accuracy", "Tone"}
        for metric in metrics.values():
            assert metric["score"] == 8
            assert metric["is_successful"] is True
            assert metric["reason"]

    @pytest.mark.asyncio
    async def test_a_score_under_the_threshold_fails_the_test(self, add_metric, run_test):
        add_metric("Accuracy")

        result = await run_test({"output": "5"}, _JudgeModel(score=2))

        assert (result.execution, result.verdict) == ("ok", "fail")

    @pytest.mark.asyncio
    async def test_a_judge_that_fails_still_leaves_a_result_with_the_answer(
        self, add_metric, run_test
    ):
        add_metric("Accuracy")

        result = await run_test(
            {"output": "The answer is 4"}, _JudgeModel(error=RuntimeError("judge is down"))
        )

        assert result.test_output["output"] == "The answer is 4"
        assert (result.execution, result.verdict) == ("error", None)
        assert result.test_metrics["metrics"]["Accuracy"]["is_successful"] is not True

    @pytest.mark.asyncio
    async def test_the_time_to_get_the_answer_is_stored(self, run_test):
        result = await run_test({"output": "Hi"})

        assert result.test_metrics["execution_time"] > 0

    @pytest.mark.asyncio
    async def test_files_the_endpoint_returns_are_not_stored_in_the_output(self, run_test):
        """They go to object storage: base64 in the row makes every list of results slow."""
        files = [{"filename": "chart.png", "data": "ZGF0YQ=="}]
        with patch("rhesis.backend.jobs.execution.executors.results._store_output_files") as store:
            result = await run_test({"output": "See the chart", "output_files": files})

        assert "output_files" not in result.test_output
        assert store.call_args.args[1:3] == (result.id, files)
