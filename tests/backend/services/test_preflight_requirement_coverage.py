"""The metric coverage preflight check, against a real Postgres.

A test counts as covered when a metric of any scope (the project's defaults, the set's, its
requirement's or its own) fits it: a multi-turn test whose only metrics are single-turn goes
unscored exactly like one with none.
"""

import pytest
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud.metric import get_test_set_requirement_metrics
from rhesis.backend.app.schemas.preflight import PreflightCheckStatus
from rhesis.backend.app.services.preflight.checks import (
    _expectation_gaps,
    _scope_metric_coverage,
)
from rhesis.backend.app.utils.crud_utils import get_or_create_type_lookup


@pytest.fixture
def coverage(test_db: Session, test_organization, db_user, db_status):
    org_id = test_organization.id
    user_id = db_user.id
    test_set = models.TestSet(
        name="Coverage Test Set", user_id=user_id, organization_id=org_id, status_id=db_status.id
    )
    test_db.add(test_set)
    # Each case says which defaults it has.
    test_db.query(models.Metric).filter(models.Metric.organization_id == org_id).update(
        {"project_default": False}
    )
    test_db.flush()

    def lookup(type_name, value):
        return get_or_create_type_lookup(test_db, type_name, value, str(org_id), str(user_id))

    def requirement(
        name,
        *,
        targets=(),
        simulated=False,
        reference=False,
        description="Its criteria",
        source=False,
        messages=None,
        expect=None,
        simulate=False,
    ):
        """A requirement with one test under it; ``name=None`` adds a test with no requirement."""
        req = None
        if name is not None:
            req = models.Requirement(
                name=name, description=description, organization_id=org_id, user_id=user_id
            )
            test_db.add(req)
            test_db.flush()
        if source:
            doc = models.Source(title=f"{name} source", organization_id=org_id, user_id=user_id)
            test_db.add(doc)
            test_db.flush()
            test_db.execute(
                models.requirement_source_association.insert().values(
                    requirement_id=req.id, source_id=doc.id, organization_id=org_id, user_id=user_id
                )
            )
        for target in targets:
            metric = models.Metric(
                config={"target": {"on": target}},
                ground_truth_required=reference,
                name=f"{name} metric",
                class_name="AccuracyMetric",
                score_type="numeric",
                evaluation_prompt="Evaluate",
                backend_type_id=lookup("BackendType", "rhesis").id,
                metric_type_id=lookup("MetricType", "custom-prompt").id,
                organization_id=org_id,
                user_id=user_id,
            )
            test_db.add(metric)
            test_db.flush()
            test_db.execute(
                models.requirement_metric_association.insert().values(
                    requirement_id=req.id,
                    metric_id=metric.id,
                    organization_id=org_id,
                    user_id=user_id,
                )
            )
        test = models.Test(
            user_id=user_id,
            organization_id=org_id,
            requirement_id=req.id if req else None,
            **(
                {
                    "messages": messages,
                    "expect_data": expect or {},
                    "simulate": simulate,
                    "goal": "Book a flight" if simulate else None,
                }
                if messages is not None
                else {"simulate": True, "goal": "Book a flight", "messages": []}
                if simulated
                else {"messages": [{"role": "user", "content": "Hi"}]}
            ),
        )
        test_db.add(test)
        test_db.flush()
        test_db.execute(
            models.test_test_set_association.insert().values(
                test_id=test.id, test_set_id=test_set.id, organization_id=org_id, user_id=user_id
            )
        )
        test_db.commit()

    def check():
        return _scope_metric_coverage(test_db, test_set.id, str(org_id))

    def goal_default():
        test_db.query(models.Metric).filter(
            models.Metric.organization_id == org_id,
            models.Metric.class_name == "GoalAchievementJudge",
        ).update({"project_default": True})
        test_db.commit()

    def set_metric(target):
        metric = models.Metric(
            config={"target": {"on": target}},
            name="Set metric",
            class_name="AccuracyMetric",
            score_type="numeric",
            evaluation_prompt="Evaluate",
            backend_type_id=lookup("BackendType", "rhesis").id,
            organization_id=org_id,
            user_id=user_id,
        )
        test_db.add(metric)
        test_db.flush()
        test_db.execute(
            models.test_set_metric_association.insert().values(
                test_set_id=test_set.id,
                metric_id=metric.id,
                organization_id=org_id,
                user_id=user_id,
            )
        )
        test_db.commit()

    check.test_set_id = test_set.id
    check.goal_default = goal_default
    check.set_metric = set_metric
    return requirement, check


@pytest.mark.integration
def test_requirement_metrics_of_a_test_set(coverage, test_db):
    """What the run drawer reads to warn under requirement metrics, as preflight judges them."""
    requirement, check = coverage
    requirement("Refunds", targets=["tool_call"])
    requirement("Bare")

    metrics = get_test_set_requirement_metrics(test_db, check.test_set_id)

    assert [m.name for m in metrics] == ["Refunds metric"]


@pytest.mark.integration
class TestRequirementMetricCoverage:
    def test_all_covered(self, coverage):
        requirement, check = coverage
        requirement("Single", targets=["turn"])
        requirement("Multi", targets=["conversation"], simulated=True)
        requirement("Each reply of a conversation", targets=["turn"], simulated=True)

        assert check().status == PreflightCheckStatus.PASSED

    def test_requirement_without_metrics_is_flagged_as_unscored(self, coverage):
        requirement, check = coverage
        requirement("Covered", targets=["turn"])
        requirement("Bare")

        result = check()
        assert result.status == PreflightCheckStatus.WARNING
        assert "1 of 2 test(s)" in result.message
        assert "Bare" in result.detail
        assert "Covered" not in result.detail
        # The run doesn't skip these tests, it runs them unscored.
        assert "won't get a pass/fail verdict" in result.detail

    def test_a_whole_test_metric_covers_a_written_test(self, coverage):
        # A test of one message is a conversation of one exchange.
        requirement, check = coverage
        requirement("Single with conversation metric", targets=["conversation"])

        assert check().status == PreflightCheckStatus.PASSED

    def test_one_fitting_metric_is_enough(self, coverage):
        requirement, check = coverage
        requirement("Mixed", targets=["conversation", "turn"])

        assert check().status == PreflightCheckStatus.PASSED

    def test_a_test_without_a_requirement_or_metric_is_warned_about(self, coverage):
        requirement, check = coverage
        requirement("Covered", targets=["turn"])
        requirement(None)

        result = check()
        assert result.status == PreflightCheckStatus.WARNING
        assert "1 of 2 test(s)" in result.message
        assert "1 test(s) with no requirement" in result.detail

    def test_the_warning_names_requirements_and_counts_tests_without_one(self, coverage):
        requirement, check = coverage
        requirement("Bare")
        requirement(None)

        result = check()
        assert result.status == PreflightCheckStatus.WARNING
        assert "Bare" in result.detail
        assert "1 test(s) with no requirement" in result.detail

    def test_a_set_metric_covers_every_test_it_fits(self, coverage):
        requirement, check = coverage
        requirement("Bare")
        requirement(None)
        check.set_metric("turn")

        assert check().status == PreflightCheckStatus.PASSED

    def test_the_goal_default_covers_a_conversation_with_a_goal(self, coverage):
        requirement, check = coverage
        requirement("Simulated", simulated=True)
        check.goal_default()

        assert check().status == PreflightCheckStatus.PASSED

    def test_a_requirement_with_no_description_and_no_source_is_warned_about(self, coverage):
        requirement, check = coverage
        requirement("Described", targets=["turn"])
        requirement("Sourced", targets=["turn"], description="  ", source=True)
        requirement("Name only", targets=["turn"], description=None)

        result = check()
        assert result.status == PreflightCheckStatus.WARNING
        assert "1 requirement(s) have no description and no sources" in result.message
        assert "Name only" in result.detail
        assert "Sourced" not in result.detail


@pytest.mark.integration
def test_ground_truth_is_counted_over_sent_messages(coverage, test_db):
    """Every sent message of a written test counts; an empty expected response counts as
    missing. History and simulations, which never have a reference, don't count."""
    requirement, check = coverage
    requirement(
        "With",
        messages=[{"role": "user", "content": "Hi"}],
        expect={"replies": [{"response": "Hello"}]},
    )
    requirement("Without", messages=[{"role": "user", "content": "Hi"}])
    requirement(
        "Blank",
        messages=[{"role": "user", "content": "Hi"}],
        expect={"replies": [{"response": ""}]},
    )
    requirement(
        "Scripted",
        messages=[
            {"role": "user", "content": "Hi"},
            {"role": "user", "content": "And?"},
            {"role": "user", "content": "Then?"},
        ],
        expect={"replies": [{"response": "Hello"}]},
    )
    requirement(
        "Given",
        messages=[
            {"role": "user", "content": "Earlier"},
            {"role": "assistant", "content": "Ok"},
            {"role": "user", "content": "Now?"},
        ],
    )
    requirement("Simulated", messages=[{"role": "user", "content": "Hi"}], simulate=True)

    response = _expectation_gaps(test_db, check.test_set_id)["response"]
    assert (response.total, response.missing) == (7, 5)


@pytest.mark.integration
def test_what_is_said_once_is_counted_over_tests(coverage, test_db):
    """Simulated tests count too, and an empty list of calls says that none are expected."""
    requirement, check = coverage
    message = [{"role": "user", "content": "Hi"}]
    requirement("Calls", messages=message, expect={"tool_calls": [{"name": "refund"}]})
    requirement("No calls", messages=message, expect={"tool_calls": []})
    requirement("Documents", messages=message, expect={"replies": [{"retrievals": ["Refunds"]}]})
    requirement("Simulated", messages=message, simulate=True)
    requirement("Nothing", messages=message)

    gaps = _expectation_gaps(test_db, check.test_set_id)
    missing = {name: (gap.missing, gap.total) for name, gap in gaps.items()}
    assert missing == {
        "response": (4, 4),
        "retrievals": (3, 4),
        "tool_calls": (3, 5),
        "goal": (4, 5),
        "restrictions": (5, 5),
        "expected": (1, 5),
    }
