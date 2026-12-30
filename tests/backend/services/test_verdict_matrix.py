"""Integration coverage for the verdict matrix: build_metric_plan's
dispatch-time snapshot feeding get_verdict_matrix's encoded grid, against a
real Postgres so v_metric_stats/v_test_result_stats are exercised for real.

The riskiest part of this feature is that a metric plan's row key must match
the JSONB key v_metric_stats reports for that metric's result -- both derive
the key the same way (name/class_name/id, suffixed on collision), but they
run in different modules (jobs/execution/metric_plan.py vs
metrics/strategies/local.py) at different times, so a drift between them
would silently blank every cell instead of raising.
"""

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import TestResultStatus
from rhesis.backend.app.outcomes import classify_metrics
from rhesis.backend.app.services.test_run import get_verdict_matrix
from rhesis.backend.app.services.verdict_matrix_cache import get_verdict_matrix_cache
from rhesis.backend.app.utils.crud_utils import get_or_create_status, get_or_create_type_lookup
from rhesis.backend.jobs.execution.metric_plan import build_metric_plan
from tests.backend.fixtures.metric_results import result_with_metrics, write_pending_metric_rows

# One sent message: judged as a single response.
ONE_MESSAGE = [{"role": "user", "content": "Hi"}]


def _metric(db, org_id, user_id, *, name, target="turn", class_name="AccuracyMetric"):
    backend_type = get_or_create_type_lookup(db, "BackendType", "rhesis", str(org_id), str(user_id))
    metric_type = get_or_create_type_lookup(
        db, "MetricType", "custom-prompt", str(org_id), str(user_id)
    )
    metric = models.Metric(
        config={"target": {"on": target}},
        name=name,
        class_name=class_name,
        score_type="numeric",
        evaluation_prompt="Evaluate",
        backend_type_id=backend_type.id,
        metric_type_id=metric_type.id,
        organization_id=org_id,
        user_id=user_id,
    )
    db.add(metric)
    db.flush()
    return metric


def _link_metric(db, requirement, metric, org_id, user_id):
    db.execute(
        models.requirement_metric_association.insert().values(
            requirement_id=requirement.id,
            metric_id=metric.id,
            organization_id=org_id,
            user_id=user_id,
        )
    )


def _execution_verdict(metrics: dict) -> dict:
    """Derive execution/verdict from a metrics dict the way the real write
    path (classify_metrics) does, so fixtures that build TestResult rows
    directly still populate the source of truth v_test_result_stats.result
    reads -- status_id alone no longer drives it.
    """
    execution, verdict = classify_metrics(metrics)
    return {"execution": execution.value, "verdict": verdict.value if verdict else None}


def _add_to_set(db, test, test_set, org_id, user_id):
    db.execute(
        models.test_test_set_association.insert().values(
            test_id=test.id,
            test_set_id=test_set.id,
            organization_id=org_id,
            user_id=user_id,
        )
    )


def _plan_run(test_set, endpoint):
    """An unsaved run of ``test_set`` on ``endpoint``, for build_metric_plan."""
    return models.TestRun(
        endpoint_id=endpoint.id,
        test_set_id=test_set.id,
        organization_id=test_set.organization_id,
        user_id=test_set.user_id,
        run_config={},
    )


@pytest.fixture
def verdict_matrix_setup(test_db: Session, test_organization, db_user, db_endpoint, db_status):
    org_id = test_organization.id
    user_id = db_user.id

    test_db.flush()

    test_set = models.TestSet(
        name="Verdict Matrix Test Set",
        user_id=user_id,
        organization_id=org_id,
        status_id=db_status.id,
    )
    test_db.add(test_set)
    test_db.flush()
    plan_run = _plan_run(test_set, db_endpoint)
    test_db.flush()

    requirement = models.Requirement(
        name="Req A",
        organization_id=org_id,
        user_id=user_id,
    )
    test_db.add(requirement)
    test_db.flush()

    backend_type = get_or_create_type_lookup(
        test_db, "BackendType", "rhesis", str(org_id), str(user_id)
    )
    metric_type = get_or_create_type_lookup(
        test_db, "MetricType", "custom-prompt", str(org_id), str(user_id)
    )

    metric = models.Metric(
        name="Accuracy",
        class_name="AccuracyMetric",
        score_type="numeric",
        evaluation_prompt="Evaluate accuracy",
        backend_type_id=backend_type.id,
        metric_type_id=metric_type.id,
        organization_id=org_id,
        user_id=user_id,
    )
    test_db.add(metric)
    test_db.flush()

    test_db.execute(
        models.requirement_metric_association.insert().values(
            requirement_id=requirement.id,
            metric_id=metric.id,
            organization_id=org_id,
            user_id=user_id,
        )
    )

    test_a = models.Test(
        messages=ONE_MESSAGE, user_id=user_id, organization_id=org_id, requirement_id=requirement.id
    )
    test_b = models.Test(
        messages=ONE_MESSAGE, user_id=user_id, organization_id=org_id, requirement_id=requirement.id
    )
    test_db.add_all([test_a, test_b])
    test_db.flush()

    for test in (test_a, test_b):
        test_db.execute(
            models.test_test_set_association.insert().values(
                test_id=test.id,
                test_set_id=test_set.id,
                organization_id=org_id,
                user_id=user_id,
            )
        )

    test_run = models.TestRun(
        name="Verdict Matrix Run",
        user_id=user_id,
        organization_id=org_id,
        status_id=db_status.id,
        endpoint_id=db_endpoint.id,
        test_set_id=test_set.id,
        project_id=None,
    )
    test_db.add(test_run)
    test_db.flush()

    pass_status = get_or_create_status(
        test_db, TestResultStatus.PASS.value, "TestResult", organization_id=str(org_id)
    )

    passed_metrics = {"Accuracy": {"is_successful": True, "score": 0.95}}
    passed_result = result_with_metrics(
        test_run_id=test_run.id,
        test_id=test_a.id,
        organization_id=org_id,
        user_id=user_id,
        status_id=pass_status.id,
        test_metrics={"metrics": passed_metrics},
        **_execution_verdict(passed_metrics),
    )
    test_db.add(passed_result)
    write_pending_metric_rows(test_db)
    test_db.commit()

    return {
        "plan_run": plan_run,
        "test_set": test_set,
        "test_run": test_run,
        "requirement": requirement,
        "metric": metric,
        "test_a": test_a,
        "test_b": test_b,
        "org_id": str(org_id),
    }


@pytest.fixture
def two_requirement_setup(test_db: Session, test_organization, db_user, db_endpoint, db_status):
    """Two requirements, one test each, both metrics named "Accuracy".

    The shared name is deliberate: it is what makes a missing group boundary
    visible, since a (test_id, metric_key) lookup with no requirement
    dimension would pull one requirement's verdict onto the other's row.
    """
    org_id = test_organization.id
    user_id = db_user.id

    test_db.flush()

    test_set = models.TestSet(
        name="Two Requirement Test Set",
        user_id=user_id,
        organization_id=org_id,
        status_id=db_status.id,
    )
    test_db.add(test_set)
    test_db.flush()
    plan_run = _plan_run(test_set, db_endpoint)
    test_db.flush()

    backend_type = get_or_create_type_lookup(
        test_db, "BackendType", "rhesis", str(org_id), str(user_id)
    )
    metric_type = get_or_create_type_lookup(
        test_db, "MetricType", "custom-prompt", str(org_id), str(user_id)
    )

    groups = {}
    for label in ("a", "b"):
        requirement = models.Requirement(
            name=f"Req {label.upper()}", organization_id=org_id, user_id=user_id
        )
        test_db.add(requirement)
        test_db.flush()

        metric = models.Metric(
            name="Accuracy",
            class_name="AccuracyMetric",
            score_type="numeric",
            evaluation_prompt="Evaluate accuracy",
            backend_type_id=backend_type.id,
            metric_type_id=metric_type.id,
            organization_id=org_id,
            user_id=user_id,
        )
        test_db.add(metric)
        test_db.flush()
        test_db.execute(
            models.requirement_metric_association.insert().values(
                requirement_id=requirement.id,
                metric_id=metric.id,
                organization_id=org_id,
                user_id=user_id,
            )
        )

        test = models.Test(
            messages=ONE_MESSAGE,
            user_id=user_id,
            organization_id=org_id,
            requirement_id=requirement.id,
        )
        test_db.add(test)
        test_db.flush()
        test_db.execute(
            models.test_test_set_association.insert().values(
                test_id=test.id,
                test_set_id=test_set.id,
                organization_id=org_id,
                user_id=user_id,
            )
        )
        groups[label] = {"requirement": requirement, "metric": metric, "test": test}

    test_run = models.TestRun(
        name="Two Requirement Run",
        user_id=user_id,
        organization_id=org_id,
        status_id=db_status.id,
        endpoint_id=db_endpoint.id,
        test_set_id=test_set.id,
    )
    test_db.add(test_run)
    test_db.flush()

    # Test A passes its metric, test B fails its own -- distinct verdicts so a
    # row picking up the wrong test's cell is unambiguous in the assertion.
    for label, status_name, is_successful in (
        ("a", TestResultStatus.PASS.value, True),
        ("b", TestResultStatus.FAIL.value, False),
    ):
        status = get_or_create_status(
            test_db, status_name, "TestResult", organization_id=str(org_id)
        )
        metrics = {"Accuracy": {"is_successful": is_successful}}
        test_db.add(
            result_with_metrics(
                test_run_id=test_run.id,
                test_id=groups[label]["test"].id,
                organization_id=org_id,
                user_id=user_id,
                status_id=status.id,
                test_metrics={"metrics": metrics},
                **_execution_verdict(metrics),
            )
        )
    write_pending_metric_rows(test_db)
    test_db.commit()

    return {
        "plan_run": plan_run,
        "test_set": test_set,
        "test_run": test_run,
        "requirement_a": groups["a"]["requirement"],
        "requirement_b": groups["b"]["requirement"],
        "test_a": groups["a"]["test"],
        "test_b": groups["b"]["test"],
        "org_id": str(org_id),
    }


class TestBuildMetricPlan:
    def test_requirement_sourced_plan_has_one_row_per_metric(
        self, test_db: Session, verdict_matrix_setup
    ):
        setup = verdict_matrix_setup
        plan = build_metric_plan(
            test_db,
            setup["plan_run"],
            setup["test_set"],
            organization_id=setup["org_id"],
        )

        assert plan["source"] == "scopes"
        assert len(plan["requirements"]) == 1
        group = plan["requirements"][0]
        assert group["id"] == str(setup["requirement"].id)
        assert group["name"] == "Req A"
        assert [m["name"] for m in group["metrics"]] == ["Accuracy"]
        assert group["metrics"][0]["ambiguous"] is False

        test_order = plan["test_order"]
        assert set(test_order) == {str(setup["test_a"].id), str(setup["test_b"].id)}

        metric_ref = str(setup["metric"].id)
        assert plan["applies"] == {
            str(setup["test_a"].id): [metric_ref],
            str(setup["test_b"].id): [metric_ref],
        }
        assert group["test_ids"] == test_order

        # What app/services/run_models.py reads to decide which models the run builds.
        assert plan["metric_backends"] == ["rhesis"]
        assert plan["has_simulated"] is False

    def test_restores_request_scope(self, test_db: Session, verdict_matrix_setup):
        """Resolving metric scopes calls bind_scope_to_session, and this runs inside
        the FastAPI request that dispatches the run -- a leaked _scope would
        apply a stale project filter to every later query on that session.
        """
        setup = verdict_matrix_setup
        before = test_db.info.get("_scope")

        build_metric_plan(
            test_db,
            setup["plan_run"],
            setup["test_set"],
            organization_id=setup["org_id"],
        )

        assert test_db.info.get("_scope") == before


class TestGetVerdictMatrix:
    def test_encodes_passed_and_pending_cells(self, test_db: Session, verdict_matrix_setup):
        setup = verdict_matrix_setup
        plan = build_metric_plan(
            test_db,
            setup["plan_run"],
            setup["test_set"],
            organization_id=setup["org_id"],
        )
        test_run = setup["test_run"]
        test_run.attributes = {"metric_plan": plan}
        write_pending_metric_rows(test_db)
        test_db.commit()
        test_db.refresh(test_run)

        matrix = get_verdict_matrix(test_db, test_run)

        assert len(matrix.rows) == 1
        row = matrix.rows[0]
        assert row.metric_name == "Accuracy"

        test_order = plan["test_order"]
        index_a = test_order.index(str(setup["test_a"].id))
        index_b = test_order.index(str(setup["test_b"].id))
        assert row.verdicts[index_a] == "P"
        assert row.verdicts[index_b] == "."
        assert row.passed == 1
        assert row.pending == 1
        assert row.failed == 0

        assert matrix.kpis.tests_total == 2
        assert matrix.kpis.tests_executed == 1
        assert matrix.kpis.verdicts_planned == 2
        assert matrix.kpis.verdicts_resolved == 1
        assert matrix.kpis.failures == 0
        # Over tests (1 of 1 executed passed), not over verdicts -- see the
        # pass_rate comment in get_verdict_matrix.
        assert matrix.kpis.pass_rate == 1.0

    @pytest.mark.parametrize(
        ("result", "cell"),
        [
            ({"is_successful": None, "score": None, "not_applicable": True}, "X"),
            ({"is_successful": None, "score": 0.4}, "S"),
            ({"is_successful": False, "score": 0.0, "error": "rate limited"}, "E"),
            ({"is_successful": False, "score": 0.0, "error": None}, "F"),
        ],
    )
    def test_a_result_reads_as_what_it_is(
        self, test_db: Session, verdict_matrix_setup, result, cell
    ):
        setup = verdict_matrix_setup
        plan = build_metric_plan(
            test_db, setup["plan_run"], setup["test_set"], organization_id=setup["org_id"]
        )
        test_run = setup["test_run"]
        test_run.attributes = {"metric_plan": plan}
        metrics = {"Accuracy": result}
        test_db.add(
            result_with_metrics(
                test_run_id=test_run.id,
                test_id=setup["test_b"].id,
                organization_id=test_run.organization_id,
                user_id=test_run.user_id,
                test_metrics={"metrics": metrics},
                **_execution_verdict(metrics),
            )
        )
        write_pending_metric_rows(test_db)
        test_db.commit()
        test_db.refresh(test_run)

        row = get_verdict_matrix(test_db, test_run).rows[0]

        index_b = plan["test_order"].index(str(setup["test_b"].id))
        assert row.verdicts[index_b] == cell
        # The set's other test is still to come.
        assert row.checked_nothing is False

    @pytest.mark.parametrize(
        ("second", "nothing"),
        [
            ({"is_successful": None, "score": None, "not_applicable": True}, True),
            ({"is_successful": False, "score": 0.0}, False),
            ({"is_successful": False, "score": 0.0, "error": "rate limited"}, False),
        ],
    )
    def test_a_metric_that_judged_no_test_says_so(
        self, test_db: Session, verdict_matrix_setup, second, nothing
    ):
        setup = verdict_matrix_setup
        test_run = setup["test_run"]
        test_run.attributes = {
            "metric_plan": build_metric_plan(
                test_db, setup["plan_run"], setup["test_set"], organization_id=setup["org_id"]
            )
        }
        for earlier in test_db.query(models.TestResult).filter_by(test_run_id=test_run.id):
            test_db.delete(earlier)
        skipped = {"is_successful": None, "score": None, "not_applicable": True}
        for test, result in ((setup["test_a"], skipped), (setup["test_b"], second)):
            metrics = {"Accuracy": result}
            test_db.add(
                result_with_metrics(
                    test_run_id=test_run.id,
                    test_id=test.id,
                    organization_id=test_run.organization_id,
                    user_id=test_run.user_id,
                    test_metrics={"metrics": metrics},
                    **_execution_verdict(metrics),
                )
            )
        write_pending_metric_rows(test_db)
        test_db.commit()
        test_db.refresh(test_run)

        assert get_verdict_matrix(test_db, test_run).rows[0].checked_nothing is nothing

    def test_columns_none_omits_test_ids(self, test_db: Session, verdict_matrix_setup):
        setup = verdict_matrix_setup
        plan = build_metric_plan(
            test_db,
            setup["plan_run"],
            setup["test_set"],
            organization_id=setup["org_id"],
        )
        test_run = setup["test_run"]
        test_run.attributes = {"metric_plan": plan}
        write_pending_metric_rows(test_db)
        test_db.commit()
        test_db.refresh(test_run)

        full = get_verdict_matrix(test_db, test_run)
        assert full.test_ids is not None
        assert len(full.test_ids) == 2

        thin = get_verdict_matrix(test_db, test_run, columns="none")
        assert thin.test_ids is None
        assert len(thin.rows) == len(full.rows)

    def test_missing_plan_falls_back_to_recorded_results(
        self, test_db: Session, verdict_matrix_setup
    ):
        """No stored metric_plan (a legacy run) -- the grid is derived from
        v_metric_stats instead of a prospective plan, and still shows the
        one metric that has a recorded verdict.
        """
        setup = verdict_matrix_setup
        test_run = setup["test_run"]
        assert not (test_run.attributes or {}).get("metric_plan")

        matrix = get_verdict_matrix(test_db, test_run)

        assert len(matrix.rows) == 1
        assert matrix.rows[0].metric_name == "Accuracy"
        assert matrix.rows[0].passed == 1


class TestTwoRequirements:
    """A metric row belongs to one requirement, so it must only span that
    requirement's own tests. Everything else in the run is a column the row
    can never have a verdict for and has to read as not-applicable.
    """

    def test_row_marks_other_requirements_tests_not_applicable(
        self, test_db: Session, two_requirement_setup
    ):
        setup = two_requirement_setup
        plan = build_metric_plan(
            test_db,
            setup["plan_run"],
            setup["test_set"],
            organization_id=setup["org_id"],
        )
        test_run = setup["test_run"]
        test_run.attributes = {"metric_plan": plan}
        write_pending_metric_rows(test_db)
        test_db.commit()
        test_db.refresh(test_run)

        matrix = get_verdict_matrix(test_db, test_run)

        test_order = plan["test_order"]
        index_a = test_order.index(str(setup["test_a"].id))
        index_b = test_order.index(str(setup["test_b"].id))

        rows_by_req = {str(row.requirement_id): row for row in matrix.rows}
        row_a = rows_by_req[str(setup["requirement_a"].id)]
        row_b = rows_by_req[str(setup["requirement_b"].id)]

        # Requirement A's row owns test A and disowns test B, and vice versa.
        assert row_a.verdicts[index_b] == "X"
        assert row_b.verdicts[index_a] == "X"

        # Test A passed, test B failed -- each must land on its own row only,
        # even though both metrics share the base key "Accuracy".
        assert row_a.verdicts[index_a] == "P"
        assert row_b.verdicts[index_b] == "F"
        assert (row_a.passed, row_a.failed) == (1, 0)
        assert (row_b.passed, row_b.failed) == (0, 1)

    def test_each_requirement_carries_its_own_tests_status(
        self, test_db: Session, two_requirement_setup
    ):
        # What lets the grid show a requirement's tests when it has no
        # metric rows at all to carry them.
        setup = two_requirement_setup
        plan = build_metric_plan(
            test_db, setup["plan_run"], setup["test_set"], organization_id=setup["org_id"]
        )
        test_run = setup["test_run"]
        test_run.attributes = {"metric_plan": plan}
        write_pending_metric_rows(test_db)
        test_db.commit()
        test_db.refresh(test_run)

        matrix = get_verdict_matrix(test_db, test_run)

        test_order = plan["test_order"]
        index_a = test_order.index(str(setup["test_a"].id))
        index_b = test_order.index(str(setup["test_b"].id))
        by_req = {str(r.id): r.test_status for r in matrix.requirements}
        status_a = by_req[str(setup["requirement_a"].id)]
        status_b = by_req[str(setup["requirement_b"].id)]

        assert (status_a[index_a], status_a[index_b]) == ("P", "X")
        assert (status_b[index_a], status_b[index_b]) == ("X", "F")

    def test_planned_verdicts_exclude_foreign_columns(
        self, test_db: Session, two_requirement_setup
    ):
        """Two requirements x one metric x one own test each = 2 planned
        cells, not 4 -- the other two are structurally not-applicable.
        """
        setup = two_requirement_setup
        plan = build_metric_plan(
            test_db,
            setup["plan_run"],
            setup["test_set"],
            organization_id=setup["org_id"],
        )
        test_run = setup["test_run"]
        test_run.attributes = {"metric_plan": plan}
        write_pending_metric_rows(test_db)
        test_db.commit()
        test_db.refresh(test_run)

        matrix = get_verdict_matrix(test_db, test_run)

        assert matrix.kpis.verdicts_planned == 2
        assert matrix.kpis.verdicts_resolved == 2


class TestSourceResolutionPerGroup:
    """Metric source is resolved per requirement group, not once from an
    arbitrary "sample" test. Asking a single test made the whole plan hostage
    to whichever test happened to sort first.
    """

    def test_requirement_less_first_test_does_not_blank_the_plan(
        self, test_db: Session, test_organization, db_user, db_endpoint, db_status
    ):
        org_id = test_organization.id
        user_id = db_user.id

        test_db.flush()

        test_set = models.TestSet(
            name="Mixed Assignment Test Set",
            user_id=user_id,
            organization_id=org_id,
            status_id=db_status.id,
        )
        test_db.add(test_set)
        test_db.flush()
        plan_run = _plan_run(test_set, db_endpoint)
        test_db.flush()

        requirement = models.Requirement(
            name="Req With Metrics", organization_id=org_id, user_id=user_id
        )
        test_db.add(requirement)
        test_db.flush()
        metric = _metric(test_db, org_id, user_id, name="Accuracy")
        _link_metric(test_db, requirement, metric, org_id, user_id)

        # Explicit ids: get_ordered_tests_for_test_set orders by Test.id, so
        # the all-zeroes id guarantees the requirement-less test is the one a
        # single-sample implementation would have asked.
        unassigned = models.Test(
            messages=ONE_MESSAGE,
            id=uuid.UUID("00000000-0000-0000-0000-000000000001"),
            user_id=user_id,
            organization_id=org_id,
            requirement_id=None,
        )
        assigned = models.Test(
            messages=ONE_MESSAGE,
            id=uuid.UUID("ffffffff-ffff-ffff-ffff-ffffffffffff"),
            user_id=user_id,
            organization_id=org_id,
            requirement_id=requirement.id,
        )
        test_db.add_all([unassigned, assigned])
        test_db.flush()
        for test in (unassigned, assigned):
            _add_to_set(test_db, test, test_set, org_id, user_id)
        write_pending_metric_rows(test_db)
        test_db.commit()

        plan = build_metric_plan(test_db, plan_run, test_set, organization_id=str(org_id))

        assert plan["test_order"][0] == str(unassigned.id)

        by_id = {g["id"]: g for g in plan["requirements"]}
        assert [m["name"] for m in by_id[str(requirement.id)]["metrics"]] == ["Accuracy"]
        assert by_id[str(requirement.id)]["test_ids"] == [str(assigned.id)]

        # The unassigned group is still present as its own (empty) bucket.
        assert by_id[None]["metrics"] == []
        assert by_id[None]["test_ids"] == [str(unassigned.id)]


class TestCustomMetricPoolsAcrossRequirements:
    """A metric that resolves from the test set, not a requirement, applies
    the same way regardless of which requirement (if any) a test belongs to.
    Grouping it under each requirement's own header would show the identical
    metric once per requirement -- the same failures counted, and displayed,
    over and over. It belongs in one requirement-less section instead.
    """

    def test_test_set_metric_gets_one_pooled_group_not_one_per_requirement(
        self, test_db: Session, test_organization, db_user, db_endpoint, db_status
    ):
        org_id = test_organization.id
        user_id = db_user.id

        test_db.flush()

        test_set = models.TestSet(
            name="Custom Metric Test Set",
            user_id=user_id,
            organization_id=org_id,
            status_id=db_status.id,
        )
        test_db.add(test_set)
        test_db.flush()
        plan_run = _plan_run(test_set, db_endpoint)
        test_db.flush()

        # Two requirements, neither with a requirement-level metric -- both
        # fall through to the test set's own metric.
        requirement_a = models.Requirement(
            name="Reliability", organization_id=org_id, user_id=user_id
        )
        requirement_b = models.Requirement(
            name="Compliance", organization_id=org_id, user_id=user_id
        )
        test_db.add_all([requirement_a, requirement_b])
        test_db.flush()

        metric = _metric(test_db, org_id, user_id, name="Custom Detector")
        test_db.execute(
            models.test_set_metric_association.insert().values(
                test_set_id=test_set.id,
                metric_id=metric.id,
                organization_id=org_id,
                user_id=user_id,
            )
        )

        test_a = models.Test(
            messages=ONE_MESSAGE,
            user_id=user_id,
            organization_id=org_id,
            requirement_id=requirement_a.id,
        )
        test_b = models.Test(
            messages=ONE_MESSAGE,
            user_id=user_id,
            organization_id=org_id,
            requirement_id=requirement_b.id,
        )
        test_db.add_all([test_a, test_b])
        test_db.flush()
        for test in (test_a, test_b):
            _add_to_set(test_db, test, test_set, org_id, user_id)

        test_run = models.TestRun(
            name="Custom Metric Run",
            user_id=user_id,
            organization_id=org_id,
            status_id=db_status.id,
            endpoint_id=db_endpoint.id,
            test_set_id=test_set.id,
        )
        test_db.add(test_run)
        test_db.flush()

        for test, is_successful in ((test_a, True), (test_b, False)):
            status = get_or_create_status(
                test_db,
                TestResultStatus.PASS.value if is_successful else TestResultStatus.FAIL.value,
                "TestResult",
                organization_id=str(org_id),
            )
            metrics = {"Custom Detector": {"is_successful": is_successful}}
            test_db.add(
                result_with_metrics(
                    test_run_id=test_run.id,
                    test_id=test.id,
                    organization_id=org_id,
                    user_id=user_id,
                    status_id=status.id,
                    test_metrics={"metrics": metrics},
                    **_execution_verdict(metrics),
                )
            )
        write_pending_metric_rows(test_db)
        test_db.commit()

        plan = build_metric_plan(test_db, plan_run, test_set, organization_id=str(org_id))

        # One pooled group, not one duplicated per requirement.
        assert len(plan["requirements"]) == 1
        group = plan["requirements"][0]
        assert group["id"] is None
        assert [m["name"] for m in group["metrics"]] == ["Custom Detector"]
        assert set(group["test_ids"]) == {str(test_a.id), str(test_b.id)}

        test_run.attributes = {"metric_plan": plan}
        write_pending_metric_rows(test_db)
        test_db.commit()
        test_db.refresh(test_run)

        matrix = get_verdict_matrix(test_db, test_run)

        # One row for the metric, spanning both tests -- not one row per
        # requirement repeating the same verdicts.
        assert len(matrix.rows) == 1
        row = matrix.rows[0]
        test_order = plan["test_order"]
        index_a = test_order.index(str(test_a.id))
        index_b = test_order.index(str(test_b.id))
        assert row.verdicts[index_a] == "P"
        assert row.verdicts[index_b] == "F"
        assert (row.passed, row.failed) == (1, 1)


class TestMetriclessRequirementKeepsItsOwnEntry:
    """A requirement with no metric of its own, and no test-set/execution-
    time metric to fall through to, resolves "none" -- not a metric shared
    across the run, just nothing resolved. It must keep its own (empty)
    entry under its own name rather than being folded into the pooled
    section, which would both rename it "Unassigned" and -- if some other
    requirement's test-set metric were pooled too -- wrongly attach that
    metric to its tests.
    """

    def test_metricless_requirement_is_not_pooled_or_renamed(
        self, test_db: Session, test_organization, db_user, db_endpoint, db_status
    ):
        org_id = test_organization.id
        user_id = db_user.id

        test_db.flush()

        test_set = models.TestSet(
            name="Metricless Requirement Test Set",
            user_id=user_id,
            organization_id=org_id,
            status_id=db_status.id,
        )
        test_db.add(test_set)
        test_db.flush()
        plan_run = _plan_run(test_set, db_endpoint)
        test_db.flush()

        # One requirement with its own metric, one with none at all -- and
        # no test-set/execution-time metric for the metric-less one to fall
        # through to.
        requirement_with_metric = models.Requirement(
            name="Has A Metric", organization_id=org_id, user_id=user_id
        )
        requirement_without_metric = models.Requirement(
            name="Has No Metric", organization_id=org_id, user_id=user_id
        )
        test_db.add_all([requirement_with_metric, requirement_without_metric])
        test_db.flush()
        metric = _metric(test_db, org_id, user_id, name="Accuracy")
        _link_metric(test_db, requirement_with_metric, metric, org_id, user_id)

        test_with_metric = models.Test(
            messages=ONE_MESSAGE,
            user_id=user_id,
            organization_id=org_id,
            requirement_id=requirement_with_metric.id,
        )
        test_without_metric = models.Test(
            messages=ONE_MESSAGE,
            user_id=user_id,
            organization_id=org_id,
            requirement_id=requirement_without_metric.id,
        )
        test_db.add_all([test_with_metric, test_without_metric])
        test_db.flush()
        for test in (test_with_metric, test_without_metric):
            _add_to_set(test_db, test, test_set, org_id, user_id)
        write_pending_metric_rows(test_db)
        test_db.commit()

        plan = build_metric_plan(test_db, plan_run, test_set, organization_id=str(org_id))

        by_id = {g["id"]: g for g in plan["requirements"]}

        metrics = by_id[str(requirement_with_metric.id)]["metrics"]
        assert [m["name"] for m in metrics] == ["Accuracy"]

        # The metric-less requirement keeps its own name and an empty
        # metrics list -- it is not folded into a pooled "Unassigned" group.
        metricless_id = str(requirement_without_metric.id)
        assert metricless_id in by_id
        assert by_id[metricless_id]["name"] == "Has No Metric"
        assert by_id[metricless_id]["metrics"] == []
        assert by_id[metricless_id]["test_ids"] == [str(test_without_metric.id)]

        # No pooled "Unassigned" bucket exists here at all -- nothing in
        # this run resolved from a test-set/execution-time source.
        assert None not in by_id


class TestApplicabilityFilteredKeys:
    """Two metrics sharing a name stay apart: each is keyed by its id."""

    def test_survivor_of_applicability_maps_to_the_bare_key(
        self, test_db: Session, test_organization, db_user, db_endpoint, db_status
    ):
        org_id = test_organization.id
        user_id = db_user.id

        test_db.flush()

        test_set = models.TestSet(
            name="Scope Filter Test Set",
            user_id=user_id,
            organization_id=org_id,
            status_id=db_status.id,
        )
        test_db.add(test_set)
        test_db.flush()
        plan_run = _plan_run(test_set, db_endpoint)
        test_db.flush()

        requirement = models.Requirement(
            name="Req Mixed Scope", organization_id=org_id, user_id=user_id
        )
        test_db.add(requirement)
        test_db.flush()

        # Same name, different targets.
        multi = _metric(
            test_db,
            org_id,
            user_id,
            name="Accuracy",
            target="conversation",
            class_name="AAAMetric",
        )
        single = _metric(
            test_db,
            org_id,
            user_id,
            name="Accuracy",
            target="turn",
            class_name="ZZZMetric",
        )
        _link_metric(test_db, requirement, multi, org_id, user_id)
        _link_metric(test_db, requirement, single, org_id, user_id)

        single_turn_test = models.Test(
            messages=ONE_MESSAGE,
            user_id=user_id,
            organization_id=org_id,
            requirement_id=requirement.id,
        )
        test_db.add(single_turn_test)
        test_db.flush()
        _add_to_set(test_db, single_turn_test, test_set, org_id, user_id)
        write_pending_metric_rows(test_db)
        test_db.commit()

        plan = build_metric_plan(test_db, plan_run, test_set, organization_id=str(org_id))

        # A test of one message is a conversation too, so both judge it, each by its id.
        metrics = plan["requirements"][0]["metrics"]
        assert sorted(m["key"] for m in metrics) == sorted([str(single.id), str(multi.id)])
        assert plan["left_out"] == []
        assert sorted(plan["applies"][str(single_turn_test.id)]) == sorted(
            [str(single.id), str(multi.id)]
        )

        # Both read as pending.
        test_run = models.TestRun(
            name="Scope Filter Run",
            user_id=user_id,
            organization_id=org_id,
            status_id=db_status.id,
            endpoint_id=db_endpoint.id,
            test_set_id=test_set.id,
            attributes={"metric_plan": plan},
        )
        test_db.add(test_run)
        write_pending_metric_rows(test_db)
        test_db.commit()

        matrix = get_verdict_matrix(test_db, test_run)
        assert sorted((str(r.metric_id), r.verdicts) for r in matrix.rows) == sorted(
            [(str(single.id), "."), (str(multi.id), ".")]
        )


class TestDuplicateResults:
    def test_newest_result_wins_per_cell(self, test_db: Session, verdict_matrix_setup):
        """A rescore (or a duplicate persist) leaves two test_result rows for
        one test. get_test_outcomes_for_run already takes the latest, so the
        verdict has to agree or the grid shows a stale cell beside a current
        status.
        """
        setup = verdict_matrix_setup
        plan = build_metric_plan(
            test_db,
            setup["plan_run"],
            setup["test_set"],
            organization_id=setup["org_id"],
        )
        test_run = setup["test_run"]
        test_run.attributes = {"metric_plan": plan}

        # The fixture already recorded a passing result for test_a. Add a
        # newer failing one for the same (test, metric).
        fail_status = get_or_create_status(
            test_db,
            TestResultStatus.FAIL.value,
            "TestResult",
            organization_id=setup["org_id"],
        )
        newer_metrics = {"Accuracy": {"is_successful": False}}
        newer = result_with_metrics(
            test_run_id=test_run.id,
            test_id=setup["test_a"].id,
            organization_id=uuid.UUID(setup["org_id"]),
            user_id=setup["test_a"].user_id,
            status_id=fail_status.id,
            test_metrics={"metrics": newer_metrics},
            created_at=datetime.now(timezone.utc) + timedelta(hours=1),
            **_execution_verdict(newer_metrics),
        )
        test_db.add(newer)
        write_pending_metric_rows(test_db)
        test_db.commit()
        test_db.refresh(test_run)

        matrix = get_verdict_matrix(test_db, test_run)

        index_a = plan["test_order"].index(str(setup["test_a"].id))
        assert matrix.rows[0].verdicts[index_a] == "F"


class TestPassRateIsOverTests:
    def test_partially_passing_test_counts_as_one_failed_test(
        self, test_db: Session, test_organization, db_user, db_endpoint, db_status
    ):
        """One test, two metrics, one passing one failing. Over verdicts that
        is 50%; over tests it is 0%, because the test as a whole failed. The
        runs list and run header both report the latter, so the grid must too.
        """
        org_id = test_organization.id
        user_id = db_user.id

        test_db.flush()

        test_set = models.TestSet(
            name="Pass Rate Test Set",
            user_id=user_id,
            organization_id=org_id,
            status_id=db_status.id,
        )
        test_db.add(test_set)
        test_db.flush()
        plan_run = _plan_run(test_set, db_endpoint)
        test_db.flush()

        requirement = models.Requirement(name="Req Mixed", organization_id=org_id, user_id=user_id)
        test_db.add(requirement)
        test_db.flush()
        good = _metric(test_db, org_id, user_id, name="Good", class_name="GoodMetric")
        bad = _metric(test_db, org_id, user_id, name="Bad", class_name="BadMetric")
        _link_metric(test_db, requirement, good, org_id, user_id)
        _link_metric(test_db, requirement, bad, org_id, user_id)

        test = models.Test(
            messages=ONE_MESSAGE,
            user_id=user_id,
            organization_id=org_id,
            requirement_id=requirement.id,
        )
        test_db.add(test)
        test_db.flush()
        _add_to_set(test_db, test, test_set, org_id, user_id)
        write_pending_metric_rows(test_db)
        test_db.commit()

        plan = build_metric_plan(test_db, plan_run, test_set, organization_id=str(org_id))

        fail_status = get_or_create_status(
            test_db, TestResultStatus.FAIL.value, "TestResult", organization_id=str(org_id)
        )
        test_run = models.TestRun(
            name="Pass Rate Run",
            user_id=user_id,
            organization_id=org_id,
            status_id=db_status.id,
            endpoint_id=db_endpoint.id,
            test_set_id=test_set.id,
            attributes={"metric_plan": plan},
        )
        test_db.add(test_run)
        test_db.flush()
        mixed_metrics = {
            "Good": {"is_successful": True},
            "Bad": {"is_successful": False},
        }
        test_db.add(
            result_with_metrics(
                test_run_id=test_run.id,
                test_id=test.id,
                organization_id=org_id,
                user_id=user_id,
                status_id=fail_status.id,
                test_metrics={"metrics": mixed_metrics},
                **_execution_verdict(mixed_metrics),
            )
        )
        write_pending_metric_rows(test_db)
        test_db.commit()
        test_db.refresh(test_run)

        matrix = get_verdict_matrix(test_db, test_run)

        rows = {r.metric_name: r for r in matrix.rows}
        assert rows["Good"].verdicts == "P"
        assert rows["Bad"].verdicts == "F"

        assert matrix.kpis.pass_rate == 0.0, "pass rate must be over tests, not verdicts"
        assert matrix.kpis.failures == 1
        assert matrix.kpis.verdicts_resolved == 2


class TestAnnotationsCount:
    """kpis.annotations_count backs the Annotations KPI card -- a coarse
    "how many tests have at least one annotation" count, cheap enough to
    compute on every live poll.
    """

    def test_zero_when_no_result_has_an_annotation(self, test_db: Session, verdict_matrix_setup):
        setup = verdict_matrix_setup
        plan = build_metric_plan(
            test_db, setup["plan_run"], setup["test_set"], organization_id=setup["org_id"]
        )
        test_run = setup["test_run"]
        test_run.attributes = {"metric_plan": plan}
        write_pending_metric_rows(test_db)
        test_db.commit()
        test_db.refresh(test_run)

        matrix = get_verdict_matrix(test_db, test_run)
        assert matrix.kpis.annotations_count == 0

    def test_counts_a_test_with_an_annotation(self, test_db: Session, verdict_matrix_setup):
        setup = verdict_matrix_setup
        plan = build_metric_plan(
            test_db, setup["plan_run"], setup["test_set"], organization_id=setup["org_id"]
        )
        test_run = setup["test_run"]
        test_run.attributes = {"metric_plan": plan}

        passed_result = (
            test_db.query(models.TestResult)
            .filter_by(test_run_id=test_run.id, test_id=setup["test_a"].id)
            .one()
        )
        annotation = models.Annotation(
            entity_type="TestResult",
            entity_id=passed_result.id,
            target_type="test_result",
            status_id=passed_result.status_id,
            organization_id=passed_result.organization_id,
            user_id=passed_result.user_id,
        )
        test_db.add(annotation)
        write_pending_metric_rows(test_db)
        test_db.commit()
        test_db.refresh(test_run)

        matrix = get_verdict_matrix(test_db, test_run)
        assert matrix.kpis.annotations_count == 1

    def test_no_annotations_gives_zero(self, test_db: Session, verdict_matrix_setup):
        setup = verdict_matrix_setup
        plan = build_metric_plan(
            test_db, setup["plan_run"], setup["test_set"], organization_id=setup["org_id"]
        )
        test_run = setup["test_run"]
        test_run.attributes = {"metric_plan": plan}
        write_pending_metric_rows(test_db)
        test_db.commit()
        test_db.refresh(test_run)

        matrix = get_verdict_matrix(test_db, test_run)
        assert matrix.kpis.annotations_count == 0


class TestIsNewer:
    """The rule behind "newest result wins per cell". Covered directly
    because the integration test cannot control the order Postgres returns
    rows in, so it would pass by luck against a last-row-wins implementation.
    """

    def test_later_timestamp_wins(self):
        from rhesis.backend.app.services.test_run import _is_newer

        earlier = datetime(2026, 1, 1, tzinfo=timezone.utc)
        later = earlier + timedelta(hours=1)
        assert _is_newer(later, earlier) is True
        assert _is_newer(earlier, later) is False

    def test_equal_timestamps_take_the_later_row(self):
        from rhesis.backend.app.services.test_run import _is_newer

        same = datetime(2026, 1, 1, tzinfo=timezone.utc)
        assert _is_newer(same, same) is True

    def test_undated_never_displaces_a_dated_row(self):
        from rhesis.backend.app.services.test_run import _is_newer

        dated = datetime(2026, 1, 1, tzinfo=timezone.utc)
        assert _is_newer(None, dated) is False
        assert _is_newer(dated, None) is True
        assert _is_newer(None, None) is False


class TestGetTestOutcomesForRun:
    """get_test_outcomes_for_run reads v_test_result_stats.result directly,
    which now derives from test_result.execution/verdict (see
    app/outcomes.py) instead of a status-name synonym list. Exercised
    against a real Postgres view -- see the module docstring.
    """

    def test_distinguishes_error_and_cancelled_from_pending(
        self,
        test_db: Session,
        test_organization,
        db_user,
        db_endpoint,
        db_test_run,
        db_status,
    ):
        """Bug this migration fixes: the old status-name CASE had no branch
        for Error or Cancelled, so both silently read as pending --
        indistinguishable from a test that hasn't run yet.
        """
        from rhesis.backend.app.crud.test_run import get_test_outcomes_for_run

        org_id = test_organization.id
        user_id = db_user.id

        tests = {
            label: models.Test(messages=ONE_MESSAGE, user_id=user_id, organization_id=org_id)
            for label in ("passed", "failed", "error", "cancelled", "not_run", "inconclusive")
        }
        test_db.add_all(tests.values())
        test_db.flush()

        for label, execution, verdict in (
            ("passed", "ok", "pass"),
            ("failed", "ok", "fail"),
            ("error", "error", None),
            ("cancelled", "cancelled", None),
            ("not_run", "not_run", None),
            ("inconclusive", "ok", "inconclusive"),
        ):
            test_db.add(
                models.TestResult(
                    test_run_id=db_test_run.id,
                    test_id=tests[label].id,
                    organization_id=org_id,
                    user_id=user_id,
                    # v_test_result_stats inner-joins status -- a row with
                    # no status_id would be invisible to the view entirely,
                    # regardless of execution/verdict.
                    status_id=db_status.id,
                    execution=execution,
                    verdict=verdict,
                )
            )
        write_pending_metric_rows(test_db)
        test_db.commit()

        outcomes = get_test_outcomes_for_run(test_db, db_test_run.id, organization_id=str(org_id))

        assert outcomes[str(tests["passed"].id)] == "passed"
        assert outcomes[str(tests["failed"].id)] == "failed"
        assert outcomes[str(tests["error"].id)] == "error"
        assert outcomes[str(tests["cancelled"].id)] == "cancelled"
        assert outcomes[str(tests["not_run"].id)] == "pending"
        # The view folds this into "pending"; a finished test with no
        # verdict must not read as one that never ran.
        assert outcomes[str(tests["inconclusive"].id)] == "inconclusive"


class TestVerdictMatrixCaching:
    """A terminal run's matrix is cached in VerdictMatrixCache; a live run's never is.

    See services/verdict_matrix_cache.py's module docstring for why only terminal
    runs are cached, and the annotation service's create/update/delete for the
    invalidation call sites this exercises.
    """

    @staticmethod
    def _mark_terminal(test_db: Session, test_run, org_id, user_id):
        """Give *test_run* a terminal status -- verdict_matrix_setup's own
        db_status fixture is named "Active", which is never terminal."""
        terminal_status = get_or_create_status(
            test_db, "Completed", "TestRun", organization_id=str(org_id), user_id=str(user_id)
        )
        test_run.status_id = terminal_status.id
        write_pending_metric_rows(test_db)
        test_db.commit()
        test_db.refresh(test_run)
        return test_run

    def test_completed_run_is_cached(self, test_db: Session, verdict_matrix_setup):
        setup = verdict_matrix_setup
        plan = build_metric_plan(
            test_db, setup["plan_run"], setup["test_set"], organization_id=setup["org_id"]
        )
        test_run = setup["test_run"]
        test_run.attributes = {"metric_plan": plan}
        self._mark_terminal(test_db, test_run, setup["org_id"], setup["test_a"].user_id)

        assert get_verdict_matrix_cache().get(str(test_run.id), None) is None

        matrix = get_verdict_matrix(test_db, test_run)

        assert matrix.is_terminal is True
        cached = get_verdict_matrix_cache().get(str(test_run.id), None)
        assert cached is not None

    def test_completed_run_serves_stale_data_until_invalidated(
        self, test_db: Session, verdict_matrix_setup
    ):
        """Demonstrates the cache actually short-circuits recomputation: a
        metrics change made without going through the invalidating write path
        (add/update/delete annotation) is invisible until invalidate() runs."""
        setup = verdict_matrix_setup
        plan = build_metric_plan(
            test_db, setup["plan_run"], setup["test_set"], organization_id=setup["org_id"]
        )
        test_run = setup["test_run"]
        test_run.attributes = {"metric_plan": plan}
        self._mark_terminal(test_db, test_run, setup["org_id"], setup["test_a"].user_id)

        first = get_verdict_matrix(test_db, test_run)
        assert first.kpis.annotations_count == 0

        # Simulate an annotation landing on test_a's result -- bypassing the
        # real annotation service (and its cache invalidation) on purpose.
        passed_result = (
            test_db.query(models.TestResult)
            .filter_by(test_run_id=test_run.id, test_id=setup["test_a"].id)
            .one()
        )
        annotation = models.Annotation(
            entity_type="TestResult",
            entity_id=passed_result.id,
            target_type="test_result",
            status_id=passed_result.status_id,
            organization_id=passed_result.organization_id,
            user_id=passed_result.user_id,
        )
        test_db.add(annotation)
        write_pending_metric_rows(test_db)
        test_db.commit()

        stale = get_verdict_matrix(test_db, test_run)
        assert stale.kpis.annotations_count == 0  # still the cached value, not recomputed

        get_verdict_matrix_cache().invalidate(str(test_run.id))

        fresh = get_verdict_matrix(test_db, test_run)
        assert fresh.kpis.annotations_count == 1

    def test_live_run_is_never_cached(self, test_db: Session, verdict_matrix_setup):
        """verdict_matrix_setup's db_status ("Active") is non-terminal by construction --
        this asserts the cache is never populated for it, not just that reads bypass it."""
        setup = verdict_matrix_setup
        plan = build_metric_plan(
            test_db, setup["plan_run"], setup["test_set"], organization_id=setup["org_id"]
        )
        test_run = setup["test_run"]
        test_run.attributes = {"metric_plan": plan}
        write_pending_metric_rows(test_db)
        test_db.commit()
        test_db.refresh(test_run)

        matrix = get_verdict_matrix(test_db, test_run)

        assert matrix.is_terminal is False
        assert get_verdict_matrix_cache().get(str(test_run.id), None) is None

    def test_columns_none_and_default_are_cached_separately(
        self, test_db: Session, verdict_matrix_setup
    ):
        setup = verdict_matrix_setup
        plan = build_metric_plan(
            test_db, setup["plan_run"], setup["test_set"], organization_id=setup["org_id"]
        )
        test_run = setup["test_run"]
        test_run.attributes = {"metric_plan": plan}
        self._mark_terminal(test_db, test_run, setup["org_id"], setup["test_a"].user_id)

        with_ids = get_verdict_matrix(test_db, test_run, columns=None)
        without_ids = get_verdict_matrix(test_db, test_run, columns="none")

        assert with_ids.test_ids is not None
        assert without_ids.test_ids is None

    def test_unparseable_cache_entry_recomputes_instead_of_raising(
        self, test_db: Session, verdict_matrix_setup
    ):
        """An entry written before a VerdictMatrix schema change must not 500 the
        grid -- it is discarded and recomputed, then overwritten."""
        setup = verdict_matrix_setup
        plan = build_metric_plan(
            test_db, setup["plan_run"], setup["test_set"], organization_id=setup["org_id"]
        )
        test_run = setup["test_run"]
        test_run.attributes = {"metric_plan": plan}
        self._mark_terminal(test_db, test_run, setup["org_id"], setup["test_a"].user_id)

        get_verdict_matrix_cache().set(str(test_run.id), None, '{"obsolete_shape": true}')

        matrix = get_verdict_matrix(test_db, test_run)

        assert matrix.test_run_id == test_run.id
        # The bad entry is replaced, so the next read is a normal hit.
        assert get_verdict_matrix_cache().get(str(test_run.id), None) != '{"obsolete_shape": true}'


class TestGoalAchievementIsADefaultMetric:
    """Every organization starts with Goal Achievement as a project default. It judges each
    conversation with a goal, in its own group, so a failed goal shows a red cell even when
    every requirement's metrics passed. Users can turn it off like any default.
    """

    @pytest.fixture
    def goal_setup(self, test_db: Session, test_organization, db_user, db_endpoint, db_status):
        org_id = test_organization.id
        user_id = db_user.id

        test_db.flush()
        test_set = models.TestSet(
            name="Goal Test Set", user_id=user_id, organization_id=org_id, status_id=db_status.id
        )
        test_db.add(test_set)
        test_db.flush()
        plan_run = _plan_run(test_set, db_endpoint)

        requirement = models.Requirement(
            name="Handle Booking", organization_id=org_id, user_id=user_id
        )
        test_db.add(requirement)
        test_db.flush()
        accuracy = _metric(test_db, org_id, user_id, name="Accuracy", target="turn")
        _link_metric(test_db, requirement, accuracy, org_id, user_id)

        multi_turn_test = models.Test(
            user_id=user_id,
            organization_id=org_id,
            requirement_id=requirement.id,
            simulate=True,
            goal="Book a flight",
        )
        single_turn_test = models.Test(
            messages=ONE_MESSAGE,
            user_id=user_id,
            organization_id=org_id,
            requirement_id=requirement.id,
        )
        test_db.add_all([multi_turn_test, single_turn_test])
        test_db.flush()
        for test in (multi_turn_test, single_turn_test):
            _add_to_set(test_db, test, test_set, org_id, user_id)
        write_pending_metric_rows(test_db)
        test_db.commit()

        return {
            "org_id": org_id,
            "user_id": user_id,
            "db_status": db_status,
            "plan_run": plan_run,
            "test_set": test_set,
            "requirement": requirement,
            "multi_turn_test": multi_turn_test,
            "single_turn_test": single_turn_test,
        }

    def _run_with_result(self, test_db, setup, plan, metrics):
        test_run = models.TestRun(
            name="Goal Run",
            user_id=setup["user_id"],
            organization_id=setup["org_id"],
            status_id=setup["db_status"].id,
            endpoint_id=setup["plan_run"].endpoint_id,
            test_set_id=setup["test_set"].id,
            run_config=setup["plan_run"].run_config,
            attributes={"metric_plan": plan},
        )
        test_db.add(test_run)
        test_db.flush()
        execution_verdict = _execution_verdict(metrics)
        status = get_or_create_status(
            test_db,
            TestResultStatus.PASS.value
            if execution_verdict["verdict"] == "pass"
            else TestResultStatus.FAIL.value,
            "TestResult",
            organization_id=str(setup["org_id"]),
        )
        test_db.add(
            result_with_metrics(
                test_run_id=test_run.id,
                test_id=setup["multi_turn_test"].id,
                organization_id=setup["org_id"],
                user_id=setup["user_id"],
                status_id=status.id,
                test_metrics={"metrics": metrics},
                **execution_verdict,
            )
        )
        write_pending_metric_rows(test_db)
        test_db.commit()
        return get_verdict_matrix(test_db, test_run)

    def _plan(self, test_db, setup):
        return build_metric_plan(
            test_db,
            setup["plan_run"],
            setup["test_set"],
            organization_id=str(setup["org_id"]),
        )

    @staticmethod
    def _goal(test_db, org_id):
        return (
            test_db.query(models.Metric)
            .filter(
                models.Metric.organization_id == org_id,
                models.Metric.class_name == "GoalAchievementJudge",
                models.Metric.project_default.is_(True),
            )
            .one()
        )

    def test_a_failed_goal_gets_its_own_row(self, test_db: Session, goal_setup):
        goal = self._goal(test_db, goal_setup["org_id"])
        plan = self._plan(test_db, goal_setup)

        mt_id = str(goal_setup["multi_turn_test"].id)
        st_id = str(goal_setup["single_turn_test"].id)
        defaults, requirement_group = plan["requirements"]
        assert defaults["scope"] == "project"
        assert defaults["test_ids"] == [mt_id]
        assert [(m["id"], m["scope"]) for m in defaults["metrics"]] == [(str(goal.id), "project")]
        assert [m["name"] for m in requirement_group["metrics"]] == ["Accuracy"]
        assert str(goal.id) in plan["applies"][mt_id]
        assert str(goal.id) not in plan["applies"][st_id]
        # A default that fits no single-turn test isn't reported as left out.
        assert plan["left_out"] == []

        matrix = self._run_with_result(
            test_db,
            goal_setup,
            plan,
            {
                "Goal Achievement": {
                    "is_successful": False,
                    "score": 0.2,
                    "metric_id": str(goal.id),
                },
                "Accuracy": {"is_successful": True, "score": 0.9},
            },
        )

        mt_col = plan["test_order"].index(mt_id)
        st_col = plan["test_order"].index(st_id)
        goal_row = next(r for r in matrix.rows if r.metric_id == goal.id)
        assert goal_row.requirement_id is None
        assert goal_row.verdicts[mt_col] == "F"
        assert goal_row.verdicts[st_col] == "X"
        accuracy_row = next(r for r in matrix.rows if r.metric_name == "Accuracy")
        assert accuracy_row.verdicts[mt_col] == "P"
        assert matrix.kpis.failures == 1

    def test_a_run_without_conversations_has_no_goal_row(self, test_db: Session, goal_setup):
        test_db.execute(
            models.test_test_set_association.delete().where(
                models.test_test_set_association.c.test_id == goal_setup["multi_turn_test"].id
            )
        )
        test_db.commit()

        plan = self._plan(test_db, goal_setup)

        assert [g["id"] for g in plan["requirements"]] == [str(goal_setup["requirement"].id)]

    def test_a_default_turned_off_no_longer_runs(self, test_db: Session, goal_setup):
        self._goal(test_db, goal_setup["org_id"]).project_default = False
        test_db.commit()

        plan = self._plan(test_db, goal_setup)

        assert all(g["scope"] != "project" for g in plan["requirements"])

    def test_a_goal_metric_a_requirement_lists_runs_like_any_other(
        self, test_db: Session, goal_setup
    ):
        goal_metric = _metric(
            test_db,
            goal_setup["org_id"],
            goal_setup["user_id"],
            name="Booking Goal",
            target="conversation",
            class_name="GoalAchievementJudge",
        )
        _link_metric(
            test_db,
            goal_setup["requirement"],
            goal_metric,
            goal_setup["org_id"],
            goal_setup["user_id"],
        )
        test_db.commit()

        plan = self._plan(test_db, goal_setup)

        assert str(goal_metric.id) in plan["applies"][str(goal_setup["multi_turn_test"].id)]

    @pytest.mark.parametrize("goal, judged", [(None, False), ("Book a flight", True)])
    def test_a_scripted_conversation_is_judged_only_with_a_goal(
        self, test_db: Session, goal_setup, goal, judged
    ):
        scripted = models.Test(
            user_id=goal_setup["user_id"],
            organization_id=goal_setup["org_id"],
            requirement_id=goal_setup["requirement"].id,
            messages=[
                {"role": "user", "content": "Hi"},
                {"role": "user", "content": "Book me a flight"},
            ],
            goal=goal,
        )
        test_db.add(scripted)
        test_db.flush()
        _add_to_set(
            test_db, scripted, goal_setup["test_set"], goal_setup["org_id"], goal_setup["user_id"]
        )
        test_db.commit()

        plan = self._plan(test_db, goal_setup)

        goal_id = str(self._goal(test_db, goal_setup["org_id"]).id)
        assert (goal_id in plan["applies"].get(str(scripted.id), [])) is judged
