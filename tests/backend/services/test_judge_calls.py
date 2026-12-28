"""The judge call estimate the run drawer shows before a run starts."""

import uuid

import pytest

from rhesis.backend.app import models
from rhesis.backend.app.services.judge_calls import JudgeCallEstimate, estimate_judge_calls
from rhesis.backend.app.services.preflight.checks import judge_calls_detail, judge_calls_message


def _metric(db, org_id, user_id, name, target="turn"):
    metric = models.Metric(
        name=name,
        class_name="NumericJudge",
        evaluation_prompt="Evaluate",
        score_type="numeric",
        threshold=0.5,
        config={"target": {"on": target}},
        organization_id=org_id,
        user_id=user_id,
    )
    db.add(metric)
    db.flush()
    return metric


@pytest.fixture
def judged_set(test_db, test_organization, db_user, db_status):
    """One written message with a metric of its own, one test with a simulation."""
    org_id, user_id = test_organization.id, db_user.id
    test_set = models.TestSet(
        name="Estimate", organization_id=org_id, user_id=user_id, status_id=db_status.id
    )
    test_db.add(test_set)
    test_db.flush()
    reply_metric = _metric(test_db, org_id, user_id, "Helpful")
    test_db.execute(
        models.test_set_metric_association.insert().values(
            test_set_id=test_set.id,
            metric_id=reply_metric.id,
            organization_id=org_id,
            user_id=user_id,
        )
    )
    own = {
        "id": str(uuid.uuid4()),
        "name": "Tone",
        "class_name": "NumericJudge",
        "backend": "rhesis",
        "evaluation_prompt": "Is the tone right?",
        "score_type": "numeric",
        "threshold": 0.5,
    }
    one_message = models.Test(
        messages=[{"role": "user", "content": "Hi"}],
        metrics=[own],
        organization_id=org_id,
        user_id=user_id,
    )
    simulated = models.Test(
        simulate=True, goal="Book a flight", max_messages=3, organization_id=org_id, user_id=user_id
    )
    test_db.add_all([one_message, simulated])
    test_db.flush()
    for test in (one_message, simulated):
        test_db.execute(
            models.test_test_set_association.insert().values(
                test_id=test.id, test_set_id=test_set.id, organization_id=org_id, user_id=user_id
            )
        )
    test_db.flush()
    return test_set


@pytest.mark.integration
class TestEstimate:
    def test_every_scope_and_penelopes_goal_judge_count(
        self, test_db, test_organization, judged_set
    ):
        estimate = estimate_judge_calls(test_db, str(test_organization.id), judged_set)

        # Helpful: once on the response, and on each reply to the 3 simulated messages.
        assert estimate.by_scope["test_set"] == 1 + 3
        assert estimate.by_scope["test"] == 1
        # Goal Achievement, the seeded default: once, on the test with a goal.
        assert estimate.by_scope["project"] == 1
        # Penelope judges the goal on each message she sends to decide when to stop.
        assert estimate.goal_stops == 3
        assert estimate.calls == 4 + 1 + 1 + 3

    def test_a_rescore_runs_no_penelope(self, test_db, test_organization, judged_set):
        estimate = estimate_judge_calls(test_db, str(test_organization.id), judged_set, replay=True)

        assert estimate.goal_stops == 0

    def test_picks_replace_the_shared_scopes_and_test_metrics_still_count(
        self, test_db, test_organization, db_user, judged_set
    ):
        picked = _metric(test_db, test_organization.id, db_user.id, "Picked", "test")

        estimate = estimate_judge_calls(
            test_db, str(test_organization.id), judged_set, picked=[picked]
        )

        # A metric on the whole test judges the one-message test too.
        assert estimate.by_scope == {"run": 2, "test": 1}


@pytest.mark.unit
class TestWording:
    def test_says_what_picks_replace_and_that_test_metrics_still_run(self):
        estimate = JudgeCallEstimate(by_scope={"run": 4, "test": 2})

        assert judge_calls_message(estimate) == "About 6 judge call(s)"
        assert judge_calls_detail(estimate) == (
            "4 from the metrics picked for this run, 2 from metrics on single tests."
            " The picked metrics replace the project defaults, the test set's and the"
            " requirements' metrics. Metrics on a single test, attached or its own, still run."
        )

    def test_names_penelopes_goal_judge(self):
        estimate = JudgeCallEstimate(by_scope={"project": 1}, goal_stops=10)

        assert judge_calls_message(estimate) == "About 11 judge call(s)"
        assert judge_calls_detail(estimate) == (
            "1 from project defaults, up to 10 from Penelope's goal judge on her messages."
        )


def test_a_reply_metric_counts_only_the_messages_that_are_sent():

    from rhesis.backend.app.services.judge_calls import _turns

    test = models.Test(
        simulate=False,
        messages=[
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hello"},
            {"role": "user", "content": "Refund ORD-1"},
            {"role": "user", "content": "Thanks"},
        ],
    )

    assert _turns(test) == 2


def test_a_simulation_counts_its_written_history_and_its_message_limit():
    """The simulation's message limit counts only what Penelope sends after the written messages."""

    from rhesis.backend.app.services.judge_calls import _simulated, _turns

    test = models.Test(
        simulate=True,
        max_messages=5,
        messages=[
            {"role": "user", "content": "Hi"},
            {"role": "user", "content": "Refund ORD-1"},
            {"role": "user", "content": "Earlier"},
            {"role": "assistant", "content": "Ok"},
        ],
    )

    assert _turns(test) == 7
    assert _simulated(test) == 5


def test_a_metric_with_no_target_counts_its_default_target():
    """A response metric's default is each reply; a conversational one's, the whole test."""
    from unittest.mock import patch

    from rhesis.backend.app.services.judge_calls import _calls

    test = models.Test(
        simulate=False,
        messages=[
            {"role": "user", "content": "a"},
            {"role": "user", "content": "b"},
            {"role": "user", "content": "c"},
        ],
    )
    judge = "rhesis.backend.app.services.judge_calls"
    with (
        patch(f"{judge}.needs_model", return_value=True),
        patch(f"{judge}.metric_class", return_value=None),
    ):
        assert _calls({"class_name": "NumericJudge"}, test) == 3
        assert _calls({"class_name": "NumericJudge", "target": {"on": "run"}}, test) == 1
        assert _calls({"class_name": "GoalAchievementJudge"}, test) == 1
