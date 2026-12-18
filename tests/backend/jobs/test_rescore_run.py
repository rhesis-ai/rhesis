"""A re-score run judges stored traces again, through the real worker and write path with real
commits: a test run's results as their tests read when they ran (A8, N12), a production window
(P3), the old results kept and a reviewer's override carried onto the new row (N9, D17)."""

import json
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
import sqlalchemy as sa

from rhesis.backend.app import models
from rhesis.backend.app.crud.metric_result import SubjectKey, results_for_trace
from rhesis.backend.app.database import SessionLocal, bind_scope_to_session
from rhesis.backend.app.schemas.metric_result import MetricResultRead
from rhesis.backend.app.services.metric_results import save_override, subject_entries
from rhesis.backend.app.services.rescore import rescore_of
from rhesis.backend.app.services.test_spec import spec_columns
from rhesis.backend.jobs.execution.rescore import execute_rescore
from rhesis.backend.jobs.telemetry.evaluate import CONVERSATION_INPUT_KEY, CONVERSATION_OUTPUT_KEY
from rhesis.sdk.spec import Expect, TestSpec, Turn
from tests.backend.fixtures.database import AdminSessionLocal
from tests.backend.fixtures.outputs import reply

pytestmark = pytest.mark.integration

WORKER = "rhesis.backend.jobs.execution.rescore"
NAME = "Accuracy"
AS_RUN = TestSpec(turns=[Turn(input="What is 2+2?", expect=Expect(response="4"))])
EDITED = TestSpec(turns=[Turn(input="What is 3+3?", expect=Expect(response="6"))])


def _commit(*rows):
    admin = AdminSessionLocal()
    try:
        admin.add_all(rows)
        admin.commit()
    finally:
        admin.close()


def _org(real_commit_test_db):
    admin = AdminSessionLocal()
    try:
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
    finally:
        admin.close()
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
    admin = AdminSessionLocal()
    try:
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
    finally:
        admin.close()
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
    admin = AdminSessionLocal()
    try:
        return list(
            admin.execute(
                sa.select(models.TestResult).where(models.TestResult.test_run_id == run_id)
            ).scalars()
        )
    finally:
        admin.close()


def _metric_rows(**where):
    admin = AdminSessionLocal()
    try:
        criteria = [getattr(models.MetricResult, k) == v for k, v in where.items()]
        return list(
            admin.execute(
                sa.select(models.MetricResult).where(
                    *criteria, models.MetricResult.level == "metric"
                )
            ).scalars()
        )
    finally:
        admin.close()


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
        admin = AdminSessionLocal()
        try:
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
        finally:
            admin.close()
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
        assert expectations.turn(0).response == "4"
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
        admin = AdminSessionLocal()
        try:
            admin.execute(
                sa.update(models.MetricResult)
                .where(models.MetricResult.id == ids.reviewed)
                .values(override={**_override(False), "overridden_at": "2999-01-01T00:00:00"})
            )
            admin.commit()
        finally:
            admin.close()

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
        admin = AdminSessionLocal()
        try:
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
        finally:
            admin.close()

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
    admin = AdminSessionLocal()
    try:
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
    finally:
        admin.close()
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
        admin = AdminSessionLocal()
        try:
            status = admin.execute(
                sa.select(models.Status.name)
                .join(models.TestRun, models.TestRun.status_id == models.Status.id)
                .where(models.TestRun.id == ids.rescore)
            ).scalar()
        finally:
            admin.close()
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
        admin = AdminSessionLocal()
        try:
            run = admin.get(models.TestRun, ids.rescore)
            run.run_config = {**run.run_config, "evaluation_model_id": judge}
            admin.commit()
        finally:
            admin.close()

        build = _rescore_window(ids, passed=True)

        assert {c.args[4] for c in build.call_args_list} == {judge}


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
        admin = AdminSessionLocal()
        try:
            admin.execute(
                sa.update(models.MetricResult)
                .where(models.MetricResult.id == ids.live)
                .values(has_override=False, override=None)
            )
            admin.commit()
        finally:
            admin.close()
        newer = _row(ids, ids.trace, passed=True, subject_span_id=ids.span, test_run_id=ids.rescore)
        _commit(newer)

        db = _session(ids)
        try:
            shown = results_for_trace(db, ids.project, ids.trace)
        finally:
            db.close()
        assert [r.id for r in shown] == [newer.id]
