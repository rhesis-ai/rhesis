"""``Metric`` and ``Metrics`` against a running backend: what is saved is what comes back."""

import pytest

from rhesis.sdk.clients import APIClient, Endpoints, Methods
from rhesis.sdk.entities import Requirement
from rhesis.sdk.entities.model import Model, Models
from rhesis.sdk.entities.saved_target import SavedTarget
from rhesis.sdk.entities.test_set import TestSet
from rhesis.sdk.enums import TestType
from rhesis.sdk.metrics import (
    CategoricalJudge,
    FieldRule,
    GoalAchievementJudge,
    Metric,
    Metrics,
    NumericJudge,
    Target,
)


def clarity(name="Clarity", **settings):
    return Metric(
        **{
            "name": name,
            "evaluation_prompt": "Is the answer easy to understand?",
            "categories": ["clear", "unclear"],
            "passing_categories": ["clear"],
            **settings,
        }
    )


def test_each_kind_comes_back_as_saved(db_cleanup):
    saved = [
        clarity(target="conversation", explanation="Readers understand it."),
        Metric(name="Quality", evaluation_prompt="How good?", min_score=0, max_score=10),
        GoalAchievementJudge(name="Goal", evaluation_prompt="Was the goal reached?"),
        FieldRule(field="duration_ms", op="<=", value=5000, name="Fast"),
    ]
    for metric in saved:
        metric.push()

    found = {metric.name: metric for metric in Metrics.all()}
    for metric in saved:
        assert type(found[metric.name]) is type(metric)
        assert found[metric.name].id == metric.id
    assert isinstance(found["Clarity"], CategoricalJudge)
    assert isinstance(found["Quality"], NumericJudge)
    assert found["Clarity"].categories == ["clear", "unclear"]
    assert found["Clarity"].target == {"on": "conversation"}
    assert found["Quality"].threshold == 5


def test_editing_and_deleting(db_cleanup):
    clarity().push()
    metric = Metrics.pull(name="clarity")
    metric.evaluation_prompt = "Would a beginner understand it?"
    metric.categories = ["clear", "partly clear", "unclear"]
    metric.push()

    again = Metrics.pull(id=metric.id)
    assert again.evaluation_prompt == "Would a beginner understand it?"
    assert again.categories == ["clear", "partly clear", "unclear"]

    assert again.delete() is True
    assert metric.id not in [m.id for m in Metrics.all()]
    assert again.delete() is False


def test_all_goes_past_the_first_page(db_cleanup):
    names = {f"Metric {n}" for n in range(105)}
    for name in names:
        clarity(name).push()
    assert names <= {metric.name for metric in Metrics.all()}


def test_names_with_an_apostrophe_and_shared_names(db_cleanup):
    quoted = clarity("User's tone")
    quoted.push()
    assert Metrics.pull(name="User's tone").id == quoted.id

    first, second = clarity("Twice"), clarity("Once")
    first.push()
    second.push()
    # push() refuses a taken name; the app and the API don't.
    APIClient().send_request(
        Endpoints.METRICS, Methods.PUT, {"name": "Twice"}, url_params=second.id
    )
    requirement = Requirement(name="Clear answers", description="d")
    requirement.push()
    with pytest.raises(ValueError, match="More than one") as refused:
        requirement.add_metric("Twice")
    assert first.id in str(refused.value) and second.id in str(refused.value)


def test_on_a_requirement_and_a_test_set(db_cleanup):
    metric = clarity()
    metric.push()
    requirement = Requirement(name="Clear answers", description="d")
    requirement.push()
    test_set = TestSet(
        name="Metric objects",
        description="d",
        short_description="d",
        test_set_type=TestType.SINGLE_TURN,
        tests=[
            {
                "category": "c",
                "topic": "t",
                "requirement": "Clear answers",
                "prompt": {"content": "Hello?"},
            }
        ],
    )
    test_set.push()

    for owner in (requirement, test_set):
        owner.add_metric(metric)
        (attached,) = owner.get_metrics()
        assert (type(attached), attached.id) == (CategoricalJudge, metric.id)
        owner.remove_metric(attached)
        assert owner.get_metrics() == []


def test_clearing_is_saved(db_cleanup):
    clarity(description="Old", evaluation_steps="Old", target="conversation").push()
    metric = Metrics.pull(name="Clarity")
    metric.description = metric.evaluation_steps = metric.target = None
    metric.push()

    again = Metrics.pull(name="Clarity")
    assert not again.description and not again.evaluation_steps
    assert again.target == {"on": "turn"}


def test_a_target_no_trace_matches_is_warned_about(db_cleanup):
    target = Target.spans(where=[("app.tier", "==", "gold")])
    with pytest.warns(UserWarning, match="app.tier"):
        clarity(target=target).push()
    assert Metrics.pull(name="Clarity").target == target.to_config()


def test_a_taken_name_and_overwriting_it(db_cleanup):
    clarity(description="Old", target="conversation").push()
    with pytest.raises(ValueError, match="already exists"):
        clarity().push()

    clarity(evaluation_prompt="New").push(overwrite=True)
    (metric,) = Metrics.all(filter="name eq 'Clarity'")
    assert metric.evaluation_prompt == "New"
    assert not metric.description
    assert metric.target == {"on": "turn"}


def test_a_model_saved_with_the_metric(db_cleanup):
    Model(name="Judge", provider="openai", model_name="gpt-4o", key="sk-test").push()
    judge = Models.pull(name="Judge")
    clarity(model=judge).push()

    metric = Metrics.pull(name="Clarity")
    assert metric.model_id == judge.id
    metric.description = "Changed"
    metric.push()
    assert Metrics.pull(name="Clarity").model_id == judge.id
    metric.model = None
    metric.push()
    assert Metrics.pull(name="Clarity").model_id is None


def test_goal_achievement_without_criteria(db_cleanup):
    GoalAchievementJudge(name="Goal", evaluation_prompt="Mine").push()
    GoalAchievementJudge(name="Goal").push(overwrite=True)
    assert not Metrics.pull(name="Goal").evaluation_prompt
    GoalAchievementJudge(name="Another").push()


def test_a_saved_target_by_name_drops_the_old_pass_rule(db_cleanup):
    SavedTarget(name="Refund calls", target={"on": "tool_call", "name": "issue_refund"}).push()
    half = {"on": "tool_call", "aggregate": "share", "min_share": 0.5}
    clarity(target=half).push()
    clarity(target="Refund calls").push(overwrite=True)
    metric = Metrics.pull(name="Clarity")
    assert metric.saved_target.name == "Refund calls"
    assert "min_share" not in metric.config.target


def test_a_reference_answer_is_saved(db_cleanup):
    clarity(requires_ground_truth=True).push()
    metric = Metrics.pull(name="Clarity")
    assert metric.requires_ground_truth is True
    metric.requires_ground_truth = False
    metric.push()
    assert Metrics.pull(name="Clarity").requires_ground_truth is False
