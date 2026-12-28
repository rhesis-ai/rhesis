"""A re-score run judges stored traces again, through the real worker and write path with real
commits: a test run's results as their tests read when they ran (A8, N12), a production window
(P3), the old results kept and a reviewer's override carried onto the new row (N9, D17)."""

import json
import threading
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from itertools import permutations
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import sqlalchemy as sa

from rhesis.backend.app import models
from rhesis.backend.app.crud.metric_result import SubjectKey, results_for_trace
from rhesis.backend.app.crud.telemetry import NotFirstRootError
from rhesis.backend.app.database import SessionLocal, bind_scope_to_session
from rhesis.backend.app.quota.enforcement import QuotaExceededError
from rhesis.backend.app.schemas.metric_result import MetricResultRead
from rhesis.backend.app.schemas.rescore_metadata import RescoreVerdict, parse_rescore_metadata
from rhesis.backend.app.scope import bypass_tenant_filter
from rhesis.backend.app.services.metric_results import save_override, subject_entries
from rhesis.backend.app.services.rescore import rescore_of
from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.jobs.execution.rescore import (
    RESCORE_TURN_CONCURRENCY,
    Outcome,
    _judge_trace,
    _verdicts_of,
    execute_rescore,
)
from rhesis.backend.jobs.execution.run import TestExecutionError
from rhesis.backend.jobs.telemetry.evaluate import CONVERSATION_INPUT_KEY, CONVERSATION_OUTPUT_KEY
from rhesis.backend.metrics.result_builder import MetricResultBuilder
from rhesis.sdk.spec import TestSpec
from tests.backend.fixtures.database import AdminSessionLocal
from tests.backend.fixtures.outputs import reply

pytestmark = pytest.mark.integration

WORKER = "rhesis.backend.jobs.execution.rescore"
NAME = "Accuracy"
AS_RUN = TestSpec(
    messages=[{"role": "user", "content": "What is 2+2?"}],
    expect={"replies": [{"response": "4"}]},
)
EDITED = TestSpec(
    messages=[{"role": "user", "content": "What is 3+3?"}],
    expect={"replies": [{"response": "6"}]},
)


@contextmanager
def _admin():
    """A session past row-level security and the organization filter."""
    with bypass_tenant_filter(), AdminSessionLocal() as admin:
        yield admin


def _commit(*rows):
    with _admin() as admin:
        admin.add_all(rows)
        admin.commit()


def _org(real_commit_test_db):
    with _admin() as admin:
        org = models.Organization(name=f"rescore-{uuid.uuid4().hex[:8]}")
        admin.add(org)
        admin.flush()
        user = models.User(email=f"rescore-{uuid.uuid4().hex[:8]}@rhesis-test.com")
        user.organization_id = org.id
        admin.add(user)
        admin.flush()
        project = models.Project(name="rescore", organization_id=org.id, user_id=user.id)
        admin.add(project)
        admin.flush()
        metric = models.Metric(
            name=NAME,
            class_name="NumericJudge",
            evaluation_prompt="Is it accurate?",
            score_type="numeric",
            threshold=0.5,
            organization_id=org.id,
            project_id=project.id,
            user_id=user.id,
        )
        admin.add(metric)
        admin.commit()
        ids = SimpleNamespace(org=org.id, user=user.id, project=project.id, metric=metric.id)
    real_commit_test_db.info["_owned_org_ids"].append(str(ids.org))
    return ids


def _session(ids):
    db = SessionLocal()
    bind_scope_to_session(db, str(ids.org), str(ids.user), str(ids.project))
    return db


def _row(ids, trace_id, *, passed, override=None, **where):
    """A combined metric row; with ``override``, a reviewer turned the verdict around."""
    automated = passed
    return models.MetricResult(
        organization_id=ids.org,
        project_id=ids.project,
        source="test" if where.get("test_result_id") else "trace",
        level="metric",
        metric_id=ids.metric,
        metric_name=NAME,
        trace_id=trace_id,
        is_successful=(not passed) if override else passed,
        automated_success=automated,
        has_override=bool(override),
        override=override,
        occurred_at=datetime.now(timezone.utc),
        **where,
    )


def _override(original):
    return {"original_value": original, "annotation_id": str(uuid.uuid4()), "overridden_by": "x"}


@pytest.fixture
def test_run_world(real_commit_test_db):
    """A run of one test, its result storing the test as it ran and a reviewer's override on
    its verdict; the test was edited since."""
    ids = _org(real_commit_test_db)
    with _admin() as admin:
        endpoint = models.Endpoint(
            name="ep",
            connection_type="REST",
            url="https://api.example.com",
            method="POST",
            organization_id=ids.org,
            user_id=ids.user,
            project_id=ids.project,
        )
        test_set = models.TestSet(name="set", organization_id=ids.org, user_id=ids.user)
        test = models.Test(
            organization_id=ids.org,
            user_id=ids.user,
            project_id=ids.project,
            **spec_columns(EDITED),
        )
        admin.add_all([endpoint, test_set, test])
        admin.flush()
        source = models.TestRun(
            organization_id=ids.org,
            user_id=ids.user,
            project_id=ids.project,
            endpoint_id=endpoint.id,
            test_set_id=test_set.id,
        )
        admin.add(source)
        admin.flush()
        trace_id = uuid.uuid4().hex
        result = models.TestResult(
            organization_id=ids.org,
            user_id=ids.user,
            test_run_id=source.id,
            test_id=test.id,
            test_output=reply("4", asked="What is 2+2?", trace_id=trace_id).dumped(),
            test_spec=AS_RUN.model_dump(mode="json", exclude_none=True),
        )
        admin.add(result)
        admin.flush()
        reviewed = _row(
            ids,
            trace_id,
            passed=False,
            override=_override(False),
            test_result_id=result.id,
            test_run_id=source.id,
        )
        rescore = models.TestRun(
            organization_id=ids.org,
            user_id=ids.user,
            project_id=ids.project,
            endpoint_id=endpoint.id,
            test_set_id=test_set.id,
            run_config={
                "metrics": [{"id": str(ids.metric), "name": NAME}],
                "rescore": {"source_run_id": str(source.id)},
            },
            attributes={"task_id": None},
        )
        admin.add_all([reviewed, rescore])
        admin.commit()
        ids.source, ids.result, ids.reviewed = source.id, result.id, reviewed.id
        ids.rescore, ids.trace, ids.test = rescore.id, trace_id, test.id
    return ids


def _verdict(ids, passed):
    """A judge's entry, stamped with its metric as the evaluator stamps it."""
    return {
        NAME: {
            "is_successful": passed,
            "score": 0.9 if passed else 0.1,
            "metric_id": str(ids.metric),
        }
    }


def _judge(ids, passed):
    evaluator = MagicMock()
    evaluator.a_evaluate = AsyncMock(return_value=_verdict(ids, passed))
    return evaluator


def _rescore(ids, evaluator, run_id=None):
    db = _session(ids)
    try:
        run = db.get(models.TestRun, run_id or ids.rescore)
        with (
            patch(f"{WORKER}.resolve_run_models", return_value=SimpleNamespace(evaluation=None)),
            patch(f"{WORKER}.MetricEvaluator", return_value=evaluator),
            patch(f"{WORKER}.trigger_results_collection") as collected,
        ):
            execute_rescore(db, run, rescore_of(run))
        return collected
    finally:
        db.close()


def _results(run_id):
    with _admin() as admin:
        return list(
            admin.execute(
                sa.select(models.TestResult).where(models.TestResult.test_run_id == run_id)
            ).scalars()
        )


def _metric_rows(**where):
    with _admin() as admin:
        criteria = [getattr(models.MetricResult, k) == v for k, v in where.items()]
        return list(
            admin.execute(
                sa.select(models.MetricResult).where(
                    *criteria, models.MetricResult.level == "metric"
                )
            ).scalars()
        )


class TestRescoreOfATestRun:
    def test_a_new_run_judges_the_same_trace_and_keeps_the_old_results(self, test_run_world):
        ids = test_run_world

        collected = _rescore(ids, _judge(ids, passed=False))

        (new,) = _results(ids.rescore)
        assert new.test_id == ids.test
        (row,) = _metric_rows(test_result_id=new.id)
        assert (row.trace_id, row.test_run_id) == (ids.trace, ids.rescore)
        # The old run's result and row are untouched (A8).
        assert [r.id for r in _results(ids.source)] == [ids.result]
        assert [r.id for r in _metric_rows(test_result_id=ids.result)] == [ids.reviewed]
        collected.assert_called_once()

    def test_a_changed_metric_judges_and_no_override_crosses_metrics(self, test_run_world):
        ids = test_run_world
        with _admin() as admin:
            tone = models.Metric(
                name="Tone",
                class_name="NumericJudge",
                evaluation_prompt="Is it polite?",
                score_type="numeric",
                threshold=0.5,
                organization_id=ids.org,
                project_id=ids.project,
                user_id=ids.user,
            )
            admin.add(tone)
            admin.flush()
            run = admin.get(models.TestRun, ids.rescore)
            run.run_config = {**run.run_config, "metrics": [{"id": str(tone.id), "name": "Tone"}]}
            admin.commit()
            tone_id = tone.id
        evaluator = MagicMock()
        evaluator.a_evaluate = AsyncMock(
            return_value={"Tone": {"is_successful": False, "score": 0.2, "metric_id": str(tone_id)}}
        )

        _rescore(ids, evaluator)

        # A8: the picked metric judges, not the one the source run used.
        assert [m.name for m in evaluator.a_evaluate.call_args.args[0]] == ["Tone"]
        (new,) = _results(ids.rescore)
        (row,) = _metric_rows(test_result_id=new.id)
        assert (row.metric_id, row.has_override, row.is_successful) == (tone_id, False, False)

    def test_it_judges_the_test_as_it_ran_not_as_edited(self, test_run_world):
        ids = test_run_world
        evaluator = _judge(ids, passed=True)

        _rescore(ids, evaluator)

        _, trace, expectations = evaluator.a_evaluate.call_args.args
        # N12: the stored spec, not the live test.
        assert trace.input == "What is 2+2?"
        assert expectations.reply(0).response == "4"
        (new,) = _results(ids.rescore)
        assert new.test_spec == AS_RUN.model_dump(mode="json", exclude_none=True)

    def test_the_override_is_carried_and_the_disagreement_flagged(self, test_run_world):
        ids = test_run_world

        _rescore(ids, _judge(ids, passed=False))

        (new,) = _results(ids.rescore)
        (row,) = _metric_rows(test_result_id=new.id)
        assert row.override["carried_from"] == str(ids.reviewed)
        # The reviewer's verdict stands over the new automated one, which still disagrees.
        assert (row.is_successful, row.automated_success, row.has_override) == (True, False, True)
        assert MetricResultRead.model_validate(row).override_disagrees is True
        assert new.verdict == "pass"

    def test_a_new_verdict_that_agrees_is_not_flagged(self, test_run_world):
        ids = test_run_world

        _rescore(ids, _judge(ids, passed=True))

        (new,) = _results(ids.rescore)
        (row,) = _metric_rows(test_result_id=new.id)
        assert row.override["carried_from"] == str(ids.reviewed)
        assert MetricResultRead.model_validate(row).override_disagrees is False

    def test_the_trace_view_shows_the_rescore(self, test_run_world):
        ids = test_run_world

        _rescore(ids, _judge(ids, passed=False))

        db = _session(ids)
        try:
            shown = results_for_trace(db, ids.project, ids.trace)
        finally:
            db.close()
        (new,) = _results(ids.rescore)
        assert [r.test_result_id for r in shown] == [new.id]

    def test_a_review_changed_after_the_rescore_wins_over_its_copy(self, test_run_world):
        ids = test_run_world
        _rescore(ids, _judge(ids, passed=False))
        with _admin() as admin:
            admin.execute(
                sa.update(models.MetricResult)
                .where(models.MetricResult.id == ids.reviewed)
                .values(override={**_override(False), "overridden_at": "2999-01-01T00:00:00"})
            )
            admin.commit()

        db = _session(ids)
        try:
            shown = results_for_trace(db, ids.project, ids.trace)
        finally:
            db.close()
        assert [r.id for r in shown] == [ids.reviewed]

    def test_taking_the_review_off_takes_its_copies_off(self, test_run_world):
        ids = test_run_world
        _rescore(ids, _judge(ids, passed=False))

        db = _session(ids)
        try:
            key = SubjectKey.for_test_result(ids.result)
            entry = dict(subject_entries(db, key)[NAME])
            entry["is_successful"] = entry.pop("override")["original_value"]
            save_override(db, key, NAME, entry)
            db.commit()
        finally:
            db.close()

        (new,) = _results(ids.rescore)
        (row,) = _metric_rows(test_result_id=new.id)
        assert (row.has_override, row.override, row.is_successful) == (False, None, False)
        # The re-score's result takes its verdict from the judge again.
        assert new.verdict == "fail"

    def test_a_later_rescore_carries_the_reviews_latest_change(self, test_run_world):
        ids = test_run_world
        _rescore(ids, _judge(ids, passed=False))
        changed = {**_override(True), "overridden_at": "2999-01-01T00:00:00"}
        with _admin() as admin:
            admin.execute(
                sa.update(models.MetricResult)
                .where(models.MetricResult.id == ids.reviewed)
                .values(is_successful=False, override=changed)
            )
            first = admin.get(models.TestRun, ids.rescore)
            second = models.TestRun(
                organization_id=ids.org,
                user_id=ids.user,
                project_id=ids.project,
                endpoint_id=first.endpoint_id,
                test_set_id=first.test_set_id,
                run_config=first.run_config,
                attributes={"task_id": None},
            )
            admin.add(second)
            admin.commit()
            second_id = second.id

        _rescore(ids, _judge(ids, passed=True), run_id=second_id)

        (new,) = _results(second_id)
        (row,) = _metric_rows(test_result_id=new.id)
        # From the source row, changed later, not the first re-score's older copy.
        assert row.override["carried_from"] == str(ids.reviewed)
        assert row.is_successful is False

    def test_a_retried_job_judges_each_result_once(self, test_run_world):
        ids = test_run_world
        evaluator = _judge(ids, passed=True)

        _rescore(ids, evaluator)
        _rescore(ids, evaluator)

        assert len(_results(ids.rescore)) == 1
        assert evaluator.a_evaluate.await_count == 1

    def test_every_repeat_of_a_test_is_judged_again(self, test_run_world):
        ids = test_run_world
        _commit(
            models.TestResult(
                organization_id=ids.org,
                user_id=ids.user,
                test_run_id=ids.source,
                test_id=ids.test,
                repeat_index=1,
                test_output=reply("4", asked="What is 2+2?", trace_id=uuid.uuid4().hex).dumped(),
                test_spec=AS_RUN.model_dump(mode="json", exclude_none=True),
            )
        )
        evaluator = _judge(ids, passed=True)

        _rescore(ids, evaluator)
        _rescore(ids, evaluator)

        assert sorted(r.repeat_index for r in _results(ids.rescore)) == [0, 1]
        assert evaluator.a_evaluate.await_count == 2

    def test_a_stored_trace_is_held_to_the_turn_stamp_rule(self, test_run_world):
        ids = test_run_world

        with patch(
            "rhesis.backend.jobs.execution.evaluation.a_evaluate_test",
            new=AsyncMock(return_value={}),
        ) as evaluate:
            _rescore(ids, _judge(ids, passed=True))

        assert evaluate.call_args.kwargs["in_run"] is True
        assert evaluate.call_args.kwargs["rescore"] is True


def _root(admin, ids, trace_id, offset=0):
    start = datetime(2026, 11, 1, tzinfo=timezone.utc) + timedelta(seconds=offset)
    return admin.execute(
        sa.text(
            """
            INSERT INTO trace (
                trace_id, span_id, parent_span_id, project_id, organization_id, environment,
                span_name, span_kind, start_time, end_time, duration_ms, status_code,
                attributes, events, links, resource
            )
            VALUES (
                :trace_id, :span_id, NULL, CAST(:project AS uuid), CAST(:org AS uuid),
                'production', 'function.chat', 'INTERNAL', :start, :end, 1.0, 'OK',
                CAST(:attributes AS jsonb), '[]', '[]', '{}'
            )
            RETURNING span_id
            """
        ),
        {
            "trace_id": trace_id,
            "span_id": uuid.uuid4().hex[:16],
            "project": str(ids.project),
            "org": str(ids.org),
            "start": start,
            "end": start + timedelta(milliseconds=1),
            "attributes": json.dumps({CONVERSATION_INPUT_KEY: "hi", CONVERSATION_OUTPUT_KEY: "yo"}),
        },
    ).scalar()


@pytest.fixture
def window_world(real_commit_test_db):
    """A production trace judged live, with a reviewer's override on its verdict."""
    ids = _org(real_commit_test_db)
    with _admin() as admin:
        project = admin.get(models.Project, ids.project)
        project.attributes = {"trace_metrics": {"metric_ids": [str(ids.metric)]}}
        trace_id = uuid.uuid4().hex
        span_id = _root(admin, ids, trace_id)
        live = _row(ids, trace_id, passed=False, override=_override(False), subject_span_id=span_id)
        rescore = models.TestRun(
            organization_id=ids.org,
            user_id=ids.user,
            project_id=ids.project,
            run_config={
                "metrics": [{"id": str(ids.metric), "name": NAME}],
                "rescore": {"window": {"trace_ids": [trace_id]}},
            },
            attributes={"task_id": None},
        )
        admin.add_all([live, rescore])
        admin.commit()
        ids.trace, ids.span, ids.live, ids.rescore = trace_id, span_id, live.id, rescore.id
    return ids


def _rescore_window(ids, passed):
    """Runs the window re-score; returns the stand-in for the production judge builder."""
    judge = MagicMock()
    judge.evaluate.return_value = _verdict(ids, passed)
    db = _session(ids)
    try:
        run = db.get(models.TestRun, ids.rescore)
        with patch(
            "rhesis.backend.jobs.telemetry.evaluate.build_evaluator", return_value=judge
        ) as build:
            execute_rescore(db, run, rescore_of(run))
        return build
    finally:
        db.close()


class TestRescoreOfAProductionWindow:
    def test_rows_of_its_own_beside_the_live_ones(self, window_world):
        ids = window_world

        _rescore_window(ids, passed=False)

        (row,) = _metric_rows(test_run_id=ids.rescore)
        assert (row.trace_id, row.subject_span_id, row.test_result_id) == (
            ids.trace,
            ids.span,
            None,
        )
        # P3: the live row stays; history, not an overwrite.
        assert [r.id for r in _metric_rows(trace_id=ids.trace, test_run_id=None)] == [ids.live]
        with _admin() as admin:
            status = admin.execute(
                sa.select(models.Status.name)
                .join(models.TestRun, models.TestRun.status_id == models.Status.id)
                .where(models.TestRun.id == ids.rescore)
            ).scalar()
        assert status == "Completed"

    def test_the_override_is_carried_and_the_trace_view_shows_the_new_row(self, window_world):
        ids = window_world

        _rescore_window(ids, passed=False)

        (row,) = _metric_rows(test_run_id=ids.rescore)
        assert row.override["carried_from"] == str(ids.live)
        assert (row.is_successful, row.automated_success) == (True, False)
        db = _session(ids)
        try:
            shown = results_for_trace(db, ids.project, ids.trace)
        finally:
            db.close()
        assert [r.id for r in shown] == [row.id]

    def test_a_picked_judge_judges_in_place_of_the_projects(self, window_world):
        ids = window_world
        judge = str(uuid.uuid4())
        with _admin() as admin:
            run = admin.get(models.TestRun, ids.rescore)
            run.run_config = {**run.run_config, "evaluation_model_id": judge}
            admin.commit()

        build = _rescore_window(ids, passed=True)

        assert {c.args[4] for c in build.call_args_list} == {judge}

    def test_a_metric_the_project_doesnt_judge_traces_with(self, window_world):
        ids = window_world
        _set_trace_metrics(ids, [])

        _rescore_window(ids, passed=True)

        assert len(_metric_rows(test_run_id=ids.rescore)) == 1

    def test_a_metric_deleted_meanwhile_stops_it(self, window_world):
        ids = window_world
        with _admin() as admin:
            admin.execute(
                sa.update(models.Metric)
                .where(models.Metric.id == ids.metric)
                .values(deleted_at=datetime.now(timezone.utc))
            )
            admin.commit()

        with pytest.raises(TestExecutionError, match="None of the chosen metrics"):
            _rescore_window(ids, passed=True)

    def test_the_token_limit_keeps_what_was_judged(self, window_world):
        ids = window_world
        with _admin() as admin:
            _root(admin, ids, ids.trace, offset=10)
            admin.commit()
        judge = MagicMock()
        judge.evaluate.return_value = _verdict(ids, True)
        limit = QuotaExceededError(MagicMock(used=1, limit=1))

        counts = _counted(ids, [judge, limit])

        assert (counts.rescored, counts.failed) == (0, 0)
        assert len(_metric_rows(test_run_id=ids.rescore)) == 1
        assert [r.id for r in _metric_rows(trace_id=ids.trace, test_run_id=None)] == [ids.live]


def _set_trace_metrics(ids, metric_ids):
    with _admin() as admin:
        project = admin.get(models.Project, ids.project)
        project.attributes = {"trace_metrics": {"metric_ids": metric_ids}}
        admin.commit()


def _counted(ids, judges):
    """Runs the window re-score with one judge per turn; returns the counts its job stores."""
    written = MagicMock()
    db = _session(ids)
    try:
        run = db.get(models.TestRun, ids.rescore)
        with patch("rhesis.backend.jobs.telemetry.evaluate.build_evaluator", side_effect=judges):
            execute_rescore(db, run, rescore_of(run), on_metadata=written)
    finally:
        db.close()
    first = parse_rescore_metadata(written.call_args_list[0].args[0])
    assert (first.traces, first.metrics) == (1, [NAME])
    return parse_rescore_metadata(written.call_args.args[0])


PASSED = {"is_successful": True, "score": 5.0}
FAILED = {"is_successful": False, "score": 0.0}
TIMED_OUT = MetricResultBuilder.timeout(backend="rhesis", name=NAME, class_name="NumericJudge")
NOTHING_TO_JUDGE = MetricResultBuilder.success(
    score=None,
    reason="Nothing to judge.",
    is_successful=None,
    backend="rhesis",
    name=NAME,
    class_name="NumericJudge",
    extra={"not_applicable": True},
)
# What the SDK returns when the judge model's answer can't be read.
NO_VERDICT = MetricResultBuilder.success(
    score=None,
    reason="The evaluation model could not produce structured output.",
    is_successful=None,
    backend="rhesis",
    name=NAME,
    class_name="NumericJudge",
    extra={"inconclusive": True},
)


@pytest.mark.parametrize(
    "turns, counted",
    [
        pytest.param([PASSED, TIMED_OUT], "passed", id="pass-timeout"),
        pytest.param([FAILED, TIMED_OUT], "failed", id="fail-timeout"),
        pytest.param([PASSED, FAILED], "failed", id="pass-fail"),
        pytest.param([TIMED_OUT, TIMED_OUT], "error", id="every-turn-timed-out"),
        pytest.param([PASSED, NOTHING_TO_JUDGE], "passed", id="pass-not-applicable"),
        pytest.param([TIMED_OUT, NOTHING_TO_JUDGE], "error", id="timeout-not-applicable"),
        pytest.param([NOTHING_TO_JUDGE, NOTHING_TO_JUDGE], "not_applicable", id="nothing-to-judge"),
        pytest.param([NO_VERDICT, NO_VERDICT], "inconclusive", id="no-verdict"),
        pytest.param([NO_VERDICT, NOTHING_TO_JUDGE], "inconclusive", id="no-verdict-na"),
        pytest.param([NO_VERDICT, PASSED], "passed", id="no-verdict-pass"),
    ],
)
def test_a_window_counts_a_trace_once_by_what_its_turns_came_to(window_world, turns, counted):
    """The turns run together, so which one times out is not fixed; the counts don't depend
    on it."""
    ids = window_world
    with _admin() as admin:
        # A carried review would change what the reviewed turn came to.
        admin.delete(admin.get(models.MetricResult, ids.live))
        _root(admin, ids, ids.trace, offset=10)
        admin.commit()
    judges = [
        MagicMock(**{"evaluate.return_value": {NAME: {**entry, "metric_id": str(ids.metric)}}})
        for entry in turns
    ]

    counts = _counted(ids, judges)

    assert (counts.rescored, counts.failed) == (1, 0)
    stored = {name: row.model_dump() for name, row in counts.metric_counts.items()}
    assert {name: {k: n for k, n in row.items() if n} for name, row in stored.items()} == {
        NAME: {counted: 1}
    }


@pytest.mark.parametrize(
    "units, verdict",
    [
        (("passed", "error", "not_applicable"), "passed"),
        (("failed", "error", "passed"), "failed"),
        (("error", "not_applicable", "inconclusive"), "error"),
        (("inconclusive", "not_applicable", "not_applicable"), "inconclusive"),
    ],
)
def test_a_metric_has_one_verdict_whatever_order_its_units_come_in(units, verdict):
    for order in permutations(units):
        phases = [{"verdicts": {NAME: RescoreVerdict(unit)}} for unit in order]
        assert _verdicts_of(phases) == {NAME: RescoreVerdict(verdict)}


class TestOneTrace:
    """One production trace's phases, with the evaluations stood in for."""

    def _judge(self, turn, conversation=None, roots=4, workers=RESCORE_TURN_CONCURRENCY):
        rows = [
            SimpleNamespace(id=f"r{i}", conversation_id="c" if conversation else None)
            for i in range(roots)
        ]
        run = MagicMock(test_run_id="run", evaluation_model_id=None)
        evaluate = "rhesis.backend.jobs.telemetry.evaluate"
        with (
            patch(f"{WORKER}.root_span_rows", return_value=rows),
            patch(f"{evaluate}.evaluate_turn_trace_metrics.run", side_effect=turn),
            patch(f"{evaluate}.evaluate_conversation_trace_metrics.run", side_effect=conversation),
            ThreadPoolExecutor(max_workers=workers) as turns,
        ):
            return _judge_trace(run, "trace", metric_ids=["m1"], turns=turns)[0]

    def test_every_turn_is_under_way_before_any_of_them_finishes(self):
        started = threading.Barrier(4, timeout=5)

        def turn(*_a, **_k):
            # Each turn waits for the other three; one at a time would time out here.
            started.wait()
            return {"status": "success"}

        assert self._judge(turn) is Outcome.JUDGED

    def test_a_turn_at_the_token_limit_leaves_the_conversation(self):
        conversation = MagicMock(return_value={"status": "success"})

        def turn(*_a, **k):
            return {"status": "quota_exceeded" if k["root_span_id"] == "r2" else "success"}

        assert self._judge(turn, conversation) is Outcome.QUOTA_EXCEEDED
        conversation.assert_not_called()

    def test_a_failed_turn_drops_the_turns_that_have_not_started(self):
        release, seen = threading.Event(), []

        def turn(*_a, **k):
            seen.append(k["root_span_id"])
            if k["root_span_id"] == "r0":
                raise RuntimeError("the judge failed")
            # Holds the one worker, so the turns behind it stay queued.
            release.wait(timeout=1)
            return {"status": "success"}

        with pytest.raises(RuntimeError):
            self._judge(turn, workers=1)

        assert "r3" not in seen

    def test_a_first_root_that_changed_is_read_again_once(self):
        conversation = MagicMock(side_effect=[NotFirstRootError("moved"), {"status": "success"}])

        outcome = self._judge(lambda *_a, **_k: {"status": "success"}, conversation)

        assert outcome is Outcome.JUDGED
        assert conversation.call_count == 2


class TestNewestFirst:
    def test_an_older_override_wins_over_a_newer_row_without_one(self, window_world):
        ids = window_world
        newer = _row(ids, ids.trace, passed=True, subject_span_id=ids.span, test_run_id=ids.rescore)
        _commit(newer)

        db = _session(ids)
        try:
            shown = results_for_trace(db, ids.project, ids.trace)
        finally:
            db.close()
        assert [r.id for r in shown] == [ids.live]

    def test_without_overrides_the_newest_written_row_wins(self, window_world):
        ids = window_world
        with _admin() as admin:
            admin.execute(
                sa.update(models.MetricResult)
                .where(models.MetricResult.id == ids.live)
                .values(has_override=False, override=None)
            )
            admin.commit()
        newer = _row(ids, ids.trace, passed=True, subject_span_id=ids.span, test_run_id=ids.rescore)
        _commit(newer)

        db = _session(ids)
        try:
            shown = results_for_trace(db, ids.project, ids.trace)
        finally:
            db.close()
        assert [r.id for r in shown] == [newer.id]
