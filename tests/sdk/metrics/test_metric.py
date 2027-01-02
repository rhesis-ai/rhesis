"""``Metric`` and ``Metrics``: one way to create, find and use every kind of metric."""

import copy
import inspect
import json
import os
import re
import subprocess
import sys
from copy import deepcopy
from dataclasses import replace
from threading import Lock
from unittest.mock import MagicMock, patch

import pytest
import requests

from rhesis.sdk.entities.model import Model, Models
from rhesis.sdk.entities.requirement import Requirement
from rhesis.sdk.entities.run_metrics import resolve_metric_id, run_metric
from rhesis.sdk.entities.saved_target import SavedTarget, SavedTargets
from rhesis.sdk.entities.test_set import TestSet
from rhesis.sdk.entities.trace import Trace, Traces
from rhesis.sdk.metrics import (
    ConversationalMetricBase,
    FieldRule,
    GoalAchievementJudge,
    Judge,
    Metric,
    MetricResult,
    Metrics,
    ResponseRule,
    Target,
    ToolCallTrajectory,
    TrajectoryJudge,
)
from rhesis.sdk.metrics.base import BaseMetric, MetricConfig
from rhesis.sdk.metrics.targets import TargetKind
from rhesis.sdk.models.base import BaseLLM

METRIC_ID = "11111111-1111-4111-8111-111111111111"
OTHER_ID = "22222222-2222-4222-8222-222222222222"

CLARITY = {
    "name": "Clarity",
    "evaluation_prompt": "Is the answer easy to understand?",
    "categories": ["clear", "unclear"],
    "passing_categories": ["clear"],
}


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    monkeypatch.setenv("RHESIS_BASE_URL", "http://test:8000")
    monkeypatch.setenv("RHESIS_API_KEY", "test-key")


def response(body, status=200):
    reply = MagicMock()
    reply.json.return_value = body
    reply.status_code = status
    return reply


@pytest.fixture
def api():
    with patch("requests.request") as request:
        yield request


def stored(class_name="Judge", backend="custom", **fields):
    """A metric as ``GET /metrics`` returns it."""
    return {
        "id": METRIC_ID,
        "name": "Clarity",
        "description": "How clear it is",
        "evaluation_prompt": "Is it clear?",
        "class_name": class_name,
        "score_type": "categorical" if class_name == "Judge" else "numeric",
        "categories": ["clear", "unclear"] if class_name == "Judge" else None,
        "passing_categories": ["clear"] if class_name == "Judge" else None,
        "backend_type": {"id": OTHER_ID, "type_value": backend},
        "metric_type": {"id": OTHER_ID, "type_value": "judge"},
        "ground_truth_required": False,
        "context_required": False,
        "config": {"target": {"on": "turn"}},
        **fields,
    }


def stored_score(**fields):
    """A stored judge that answers with a score."""
    return stored(
        **{"score_type": "numeric", "categories": None, "passing_categories": None, **fields}
    )


class FakeJudgeModel(BaseLLM):
    """A model that answers with a fixed verdict and keeps the prompt it got."""

    def __init__(self, score):
        self.score = score
        self.prompt = None
        super().__init__("fixed")

    def load_model(self, *args, **kwargs):
        return self

    def generate(self, prompt, *args, **kwargs):
        self.prompt = prompt
        return {"score": self.score, "reason": "because"}

    async def a_generate(self, prompt, *args, **kwargs):
        return self.generate(prompt)

    def generate_batch(self, *args, **kwargs):
        raise NotImplementedError


class TestCreating:
    def test_categories_make_it_answer_with_a_category(self):
        metric = Metric(**CLARITY)
        assert type(metric) is Judge
        assert metric.class_name == "Judge"

    @pytest.mark.parametrize(
        "scale",
        [
            {"min_score": 0, "max_score": 10},
            {"threshold": 0.7},
            {"threshold": 0.7, "threshold_operator": ">"},
        ],
    )
    def test_a_score_range_or_threshold_makes_it_answer_with_a_score(self, scale):
        metric = Metric(name="Quality", evaluation_prompt="How good?", **scale)
        assert type(metric) is Judge
        for key, value in scale.items():
            assert getattr(metric, key) == value

    def test_it_says_what_to_give_when_neither_is(self):
        with pytest.raises(ValueError, match=r"(?s)say how it answers.*categories.*min_score"):
            Metric(name="Clarity", evaluation_prompt="Is it clear?")

    def test_both_are_refused(self):
        with pytest.raises(ValueError, match="either categories or a score"):
            Metric(**CLARITY, threshold=0.5)

    def test_a_misspelled_setting_is_refused(self):
        with pytest.raises(TypeError, match="treshold"):
            Metric(name="Quality", evaluation_prompt="How good?", max_score=1, treshold=0.5)

    @pytest.mark.parametrize("missing", ["name", "evaluation_prompt"])
    def test_name_and_prompt_are_required(self, missing):
        with pytest.raises(TypeError, match=missing):
            Metric(**{k: v for k, v in CLARITY.items() if k != missing})

    def test_it_runs_without_a_reference_answer(self):
        result = Metric(**CLARITY, model=FakeJudgeModel("clear")).evaluate(input="q", output="a")
        assert (result.score, result.details["is_successful"]) == ("clear", True)

    def test_it_judges_a_conversation(self):
        model = FakeJudgeModel("clear")
        metric = Metric(**CLARITY, target="conversation", model=model)
        result = metric.evaluate(
            conversation=[
                {"role": "user", "content": "first question"},
                {"role": "assistant", "content": "first answer"},
                {"role": "user", "content": "second question"},
                {"role": "assistant", "content": "second answer"},
            ]
        )
        assert result.details["is_successful"] is True
        assert "first answer" in model.prompt and "second answer" in model.prompt

    def test_push_stores_it_under_the_class_the_platform_knows(self, api):
        api.return_value = response({"id": METRIC_ID})
        metric = Metric(**CLARITY, target="conversation")
        metric.push()
        body = api.call_args.kwargs["json"]
        assert api.call_args.kwargs["method"] == "POST"
        assert body["class_name"] == "Judge"
        assert body["config"]["target"] == {"on": "conversation"}
        assert metric.id == METRIC_ID


SCORED = {"name": "Quality", "evaluation_prompt": "How good?", "min_score": 0, "max_score": 10}


class TestWrongInput:
    """Each mistake is refused when the metric is created, saying what to do instead."""

    @pytest.mark.parametrize(
        "change, says",
        [
            ({"name": " "}, "name must be text and can't be empty"),
            ({"name": None}, "name must be text and can't be empty"),
            ({"evaluation_prompt": ""}, "evaluation_prompt must be text and can't be empty"),
            ({"evaluation_prompt": ["x"]}, "evaluation_prompt must be text"),
            ({"description": 5}, "description must be text"),
            ({"evaluation_steps": ["a", "b"]}, "evaluation_steps must be text"),
            ({"categories": "clear, unclear"}, "categories must be a list of texts"),
            ({"categories": [1, 2]}, "categories must be a list of texts"),
            ({"categories": ["clear", " "]}, "categories must be a list of texts"),
            ({"categories": None}, "categories must be a list of texts"),
            ({"categories": ["clear"]}, "at least 2"),
            ({"categories": ["clear", "Clear "]}, "the same answer twice"),
            ({"passing_categories": None}, "must say which of ['clear', 'unclear'] pass"),
            ({"passing_categories": []}, "must say which of ['clear', 'unclear'] pass"),
            ({"passing_categories": ["Clear"]}, "Did you mean 'clear'?"),
            ({"passing_categories": ["good"]}, "'good' is not one of ['clear', 'unclear']"),
            ({"target": "conversatoin"}, "Did you mean 'conversation'?"),
            ({"target": 5}, "target must be a name such as 'turn'"),
            ({"target": {"on": "nowhere"}}, "target is not valid"),
            ({"judge_input": "traces"}, "judge_input must be one of input_output, trace"),
            ({"trace_text_max_chars": 5}, "trace_text_max_chars must be a whole number"),
            ({"score_type": "numeric"}, "describe a categorical metric"),
            ({"model": " "}, "model can't be empty"),
            ({"model": 5}, "model must be a model or its name"),
        ],
    )
    def test_with_categories(self, change, says):
        with pytest.raises(ValueError) as refused:
            Metric(**{**CLARITY, **change})
        assert says in str(refused.value)

    @pytest.mark.parametrize(
        "change, says",
        [
            ({"min_score": "0"}, "min_score must be a number, not '0'"),
            ({"threshold": True}, "threshold must be a number"),
            ({"threshold": float("nan")}, "threshold must be a number"),
            ({"min_score": None}, "give min_score too"),
            ({"max_score": None}, "give max_score too"),
            ({"min_score": 10, "max_score": 0}, "min_score (10) must be below max_score (0)"),
            ({"threshold": 11}, "threshold must be between 0 and 10, not 11"),
            (
                {"min_score": None, "max_score": None, "threshold": 7},
                "Without min_score and max_score, scores run from 0 to 1",
            ),
            ({"threshold": 5, "threshold_operator": "=>"}, "must be one of"),
            ({"threshold_operator": ">"}, "needs a threshold"),
            ({"threshold": 10, "threshold_operator": ">"}, "could never pass"),
            ({"threshold": 0, "threshold_operator": "<"}, "could never pass"),
        ],
    )
    def test_with_a_score(self, change, says):
        with pytest.raises(ValueError) as refused:
            Metric(**{**SCORED, **change})
        assert says in str(refused.value)

    def test_everything_wrong_is_said_at_once(self):
        with pytest.raises(ValueError) as refused:
            Metric(**{**CLARITY, "evaluation_prompt": "", "categories": ["clear"], "target": 5})
        assert str(refused.value).count("\n  - ") == 3

    def test_a_close_setting_name_is_suggested(self):
        with pytest.raises(TypeError, match="Did you mean 'passing_categories'"):
            Metric(**CLARITY, passing_category=["clear"])

    @pytest.mark.parametrize(
        "platform_name, hint",
        [("ground_truth_required", "requires_ground_truth"), ("config", "judge_input as settings")],
    )
    def test_a_platform_name_says_what_to_write(self, platform_name, hint):
        with pytest.raises(TypeError, match=hint):
            Metric(name="Clear", evaluation_prompt="Is it clear?", **{platform_name: True})

    def test_settings_go_by_name(self):
        with pytest.raises(TypeError, match="by name"):
            Metric("Clarity", "Is it clear?")

    @pytest.mark.parametrize(
        "settings",
        [
            {**CLARITY, "passing_categories": ["clear", "unclear"]},
            {**SCORED, "threshold": 0},
            {**SCORED, "threshold": 10, "threshold_operator": "<="},
        ],
    )
    def test_one_that_can_never_fail_warns(self, settings):
        with pytest.warns(UserWarning, match="can never fail") as caught:
            Metric(**settings)
        assert caught[0].filename == __file__

    @pytest.mark.parametrize(
        "settings",
        [
            CLARITY,
            {**CLARITY, "categories": ("clear", "unclear"), "passing_categories": "clear"},
            {**CLARITY, "target": "My saved target"},
            {**CLARITY, "target": {"on": "tool_call", "name": "refund"}},
            {**CLARITY, "judge_input": "trace", "trace_text_max_chars": 1000},
            SCORED,
            {**SCORED, "threshold": 7, "threshold_operator": ">="},
            {**SCORED, "min_score": -1.5, "threshold": 0, "threshold_operator": "<"},
        ],
    )
    def test_good_input_is_quiet(self, settings, recwarn):
        assert isinstance(Metric(**settings), Metric)
        assert not [w for w in recwarn if w.category is UserWarning]

    def test_where_metrics_are_used(self):
        test_set = TestSet(id="ts-1", name="s", description="d", short_description="d")
        for one in ("Clarity", Metric(**CLARITY)):
            for use in (test_set.add_metrics, test_set.remove_metrics, test_set._resolve_metrics):
                with pytest.raises(TypeError, match="takes a list"):
                    use(one)
        for wrong in (5, "", None, Judge):
            with pytest.raises(TypeError, match="its name or its id"):
                test_set.add_metric(wrong)
            with pytest.raises(TypeError, match="its name or its id"):
                test_set._resolve_metrics([wrong])


class TestGenerated:
    """``Metric(**MetricSynthesizer().generate(...))``, as the docs show it."""

    @pytest.mark.parametrize(
        "answer",
        [
            {"score_type": "categorical", **CLARITY, "min_score": None},
            {"score_type": "numeric", **SCORED, "threshold": 7, "categories": []},
        ],
    )
    def test_a_generated_metric_can_be_created_and_saved(self, api, answer):
        from rhesis.sdk.metrics import MetricSynthesizer

        texts = dict.fromkeys(("description", "evaluation_steps", "reasoning", "explanation"), "t")
        model = MagicMock()
        model.generate.return_value = {**texts, **answer, "target": {"on": "conversation"}}
        metric = Metric(**MetricSynthesizer(model=model).generate("judge it"))
        assert type(metric) is Judge
        assert metric.score_type == answer["score_type"]

        api.return_value = response({"id": METRIC_ID})
        metric.push()
        body = api.call_args.kwargs["json"]
        assert (body["explanation"], body["score_type"]) == ("t", answer["score_type"])

    def test_a_pulled_rule_can_be_changed_and_saved(self, api):
        config = {"field": "duration_ms", "op": "<=", "value": 5000}
        api.return_value = response([stored("FieldRule", backend="rhesis", config=config)])
        (rule,) = Metrics.all()
        rule.push()
        assert api.call_args.kwargs["json"]["config"]["value"] == 5000
        rule.value, rule.name = 100, "Fast"
        rule.push()
        body = api.call_args.kwargs["json"]
        assert (body["name"], body["config"]["value"]) == ("Fast", 100)

    def test_a_target_of_its_own_replaces_the_saved_one_it_was_pushed_with(self, api):
        metric = Metric(**CLARITY, target="My target")
        api.return_value = response(
            {
                "id": METRIC_ID,
                "saved_target": {
                    "id": OTHER_ID,
                    "name": "My target",
                    "definition": {"on": "tool_call"},
                },
                "config": {"target": {"on": "tool_call"}},
            }
        )
        metric.push()
        assert metric.saved_target.id == OTHER_ID

        metric.target = "conversation"
        api.return_value = response({"id": METRIC_ID})
        metric.push()
        body = api.call_args.kwargs["json"]
        assert body["config"]["target"] == {"on": "conversation"}
        assert body["saved_target_id"] is None

    @pytest.mark.parametrize("settings", [CLARITY, SCORED])
    def test_the_explanation_can_be_changed_and_is_kept(self, api, settings):
        metric = Metric(**settings, explanation="first")
        assert Metric.from_dict(metric.to_dict()).explanation == "first"
        metric.explanation = "second"
        api.return_value = response({"id": METRIC_ID})
        metric.push()
        assert api.call_args.kwargs["json"]["explanation"] == "second"

    @pytest.mark.parametrize("class_name", ["Judge", "TrajectoryJudge", "FieldRule"])
    def test_a_stored_explanation_is_read(self, api, class_name):
        config = {"field": "status", "op": "==", "value": "ok"} if class_name == "FieldRule" else {}
        api.return_value = response([stored(class_name, explanation="why", config=config)])
        assert Metrics.all()[0].explanation == "why"

    def test_after_saving_the_metric_and_its_config_agree(self, api):
        api.return_value = response({"id": METRIC_ID})
        metric = Metric(**SCORED)
        metric.config.threshold = 8
        metric.push()
        assert metric.threshold == 8
        metric.threshold = 5
        metric.push()
        assert api.call_args.kwargs["json"]["threshold"] == 5

        by_category = Metric(**CLARITY, model=FakeJudgeModel("clear"))
        by_category.passing_categories = "unclear"
        by_category.push()
        result = by_category.evaluate(input="q", output="a")
        assert result.details["is_successful"] is False

    def test_a_refused_change_can_be_taken_back(self, api):
        metric = Metric(**SCORED)
        api.side_effect = requests.ConnectionError
        metric.threshold = 8
        with pytest.raises(requests.ConnectionError):
            metric.push()
        api.side_effect = None
        api.return_value = response({"id": METRIC_ID})
        metric.threshold = 5
        metric.push()
        assert api.call_args.kwargs["json"]["threshold"] == 5


class TestWrongChanges:
    """A wrong change is refused, never dropped or stored broken."""

    @pytest.mark.parametrize(
        "settings, change, problem",
        [
            (CLARITY, {"name": None}, "name must be text"),
            (CLARITY, {"name": " "}, "name must be text"),
            (CLARITY, {"evaluation_prompt": None}, "evaluation_prompt must be text"),
            (CLARITY, {"evaluation_prompt": 5}, "evaluation_prompt must be text"),
            (CLARITY, {"categories": ["clear", "clear"]}, "same answer twice"),
            (CLARITY, {"categories": "clear"}, "must be a list of texts"),
            (CLARITY, {"passing_categories": None}, "must say which"),
            (CLARITY, {"target": "conversaton"}, "Did you mean 'conversation'"),
            (CLARITY, {"judge_input": "traces"}, "judge_input must be one of"),
            (SCORED, {"threshold": "8"}, "threshold must be a number"),
            (SCORED, {"threshold": float("nan")}, "threshold must be a number"),
            (SCORED, {"threshold_operator": "=>"}, "threshold_operator must be one of"),
            (SCORED, {"max_score": 3}, "threshold must be between"),
            (SCORED, {"score_type": "categorical"}, "describe a numeric metric"),
        ],
    )
    def test_it_is_refused_before_saving(self, api, settings, change, problem):
        metric = Metric(**{**settings, "threshold": 5} if settings is SCORED else settings)
        for key, value in change.items():
            setattr(metric, key, value)
        with pytest.raises(ValueError, match="can't be changed") as refused:
            metric.push()
        assert problem in str(refused.value)
        api.assert_not_called()

    def test_a_setting_it_does_not_have(self):
        with pytest.raises(AttributeError, match="has no threshold"):
            Metric(**CLARITY).threshold = 3
        with pytest.raises(AttributeError, match="has no categories"):
            Metric(**SCORED).categories = ["a", "b"]
        with pytest.raises(AttributeError, match="Did you mean 'threshold'"):
            Metric(**SCORED).treshold = 3

    def test_your_own_class_and_other_names_are_left_alone(self):
        class Mine(Judge):
            pass

        mine = Mine(evaluation_prompt="p", name="n")
        mine.treshold = 3
        Metric(**CLARITY).owner_team = "support"

    def test_an_old_flaw_does_not_stop_another_change(self, api):
        api.return_value = response([stored(categories=["clear", "clear", "unclear"])])
        metric = Metrics.pull(name="Clarity")
        metric.description = "New"
        metric.push()
        assert api.call_args.kwargs["json"]["description"] == "New"


class TestChangesInPlace:
    @pytest.mark.parametrize(
        "change",
        [
            lambda metric: metric.categories.append("vague"),
            lambda metric: metric.config.categories.append("vague"),
        ],
    )
    def test_they_are_saved(self, api, change):
        api.return_value = response([stored()])
        metric = Metrics.pull(name="Clarity")
        change(metric)
        metric.push()
        assert "vague" in api.call_args.kwargs["json"]["categories"]

    def test_they_are_checked(self, api):
        metric = Metric(**CLARITY)
        metric.categories.append("clear")
        with pytest.raises(ValueError, match="same answer twice"):
            metric.push()


class TestChangesThroughConfig:
    """``metric.config.x = ...`` is saved and checked as ``metric.x = ...`` is."""

    def test_clearing(self, api):
        api.return_value = response([stored(description="Old", config={"target": {"on": "run"}})])
        metric = Metrics.pull(name="Clarity")
        metric.config.description = metric.config.target = None
        metric.push()
        body = api.call_args.kwargs["json"]
        assert body["description"] == ""
        assert body["config"]["target"] == {"on": "turn"}
        assert metric.description == ""

    def test_it_is_checked(self, api):
        metric = Metric(**CLARITY)
        metric.config.evaluation_prompt = " "
        with pytest.raises(ValueError, match="evaluation_prompt must be text"):
            metric.push()
        api.assert_not_called()

    def test_a_target_of_its_own_replaces_the_saved_one(self, api):
        saved = {"id": "t-1", "name": "Refund calls"}
        record = stored(config={"target": {"on": "tool_call"}}, saved_target=saved)
        api.return_value = response([record])
        metric = Metrics.pull(name="Clarity")
        metric.config.target = {"on": "conversation"}
        metric.push()
        body = api.call_args.kwargs["json"]
        assert body["saved_target_id"] is None
        assert body["config"]["target"] == {"on": "conversation"}


class TestYourOwnClass:
    """What a class of your own could do before ``Metric``, it still can."""

    def test_to_config_is_what_push_saves(self, api):
        class Mine(Judge):
            def to_config(self):
                return replace(self.config, description="From to_config")

        api.side_effect = platform = Platform()
        Mine(name="n", evaluation_prompt="p").push()
        assert platform.sent[0][1]["description"] == "From to_config"

    def test_a_config_that_cannot_be_copied(self):
        class Mine(Judge):
            def __init__(self):
                super().__init__(name="n", evaluation_prompt="p")
                self.config.parameters = {"client": Lock()}

        assert Mine().name == "n"

    def test_its_model_is_its_own(self):
        class Mine(BaseMetric):
            def __init__(self):
                self.config = MetricConfig(name="m")
                super().__init__(self.config, model=FakeJudgeModel(1))

            def evaluate(self, input="", output=""):
                return MetricResult(score=1.0)

        metric = Mine()
        metric.model = "my-judge"
        assert metric.model == "my-judge"


class Platform:
    """The metrics route, kept in memory."""

    def __init__(self, *records):
        self.records = list(records)
        self.sent = []

    def __call__(self, method, url, json=None, params=None, **_):
        if method == "GET":
            name = re.search(r"eq '(.*)'", params["$filter"])[1].replace("''", "'")
            return response([r for r in self.records if r["name"].lower() == name])
        self.sent.append((method, json))
        return response({"id": METRIC_ID if method == "POST" else url.rsplit("/", 1)[-1]})


class TestSameName:
    def test_a_taken_name_is_refused(self, api):
        api.side_effect = platform = Platform(stored(name="CLARITY"))
        with pytest.raises(ValueError, match="already exists") as refused:
            Metric(**CLARITY).push()
        assert METRIC_ID in str(refused.value) and "overwrite=True" in str(refused.value)
        assert platform.sent == []

    def test_a_free_name_is_created_with_overwrite_too(self, api):
        api.side_effect = platform = Platform()
        Metric(**CLARITY).push(overwrite=True)
        assert [method for method, _ in platform.sent] == ["POST"]

    def test_overwriting_leaves_nothing_of_the_old_one(self, api):
        api.side_effect = platform = Platform(
            stored(description="Old", evaluation_steps="Old", model_id="m-1")
        )
        metric = Metric(**CLARITY)
        metric.push(overwrite=True)
        ((method, body),) = platform.sent
        assert method == "PUT"
        assert metric.id == METRIC_ID
        assert body["description"] == body["evaluation_steps"] == ""
        assert body["config"]["target"] == {"on": "turn"}
        assert body["model_id"] is None

    def test_overwriting_with_a_judge_that_has_its_own_criteria(self, api):
        api.side_effect = platform = Platform(
            stored("GoalAchievementJudge", name="Goal", evaluation_prompt="Old criteria")
        )
        GoalAchievementJudge(name="Goal").push(overwrite=True)
        assert platform.sent[0][1]["evaluation_prompt"] == ""

    def test_a_judge_with_its_own_criteria_can_be_created(self, api):
        api.side_effect = platform = Platform()
        GoalAchievementJudge(name="Goal").push()
        assert platform.sent[0][1]["evaluation_prompt"] == ""

    def test_overwriting_with_a_saved_target_by_name_drops_the_old_pass_rule(self, api):
        api.side_effect = platform = Platform(stored())
        target = SavedTarget(id="t-1", name="Refund calls", target={"on": "tool_call"})
        with patch.object(SavedTargets, "pull", return_value=target):
            Metric(**CLARITY, target="Refund calls").push(overwrite=True)
        body = platform.sent[0][1]
        assert body["saved_target_id"] == "t-1"
        assert body["config"]["target"] == {"on": "tool_call"}

    def test_overwriting_one_of_several_is_refused(self, api):
        api.side_effect = Platform(stored(), stored(id="other"))
        with pytest.raises(ValueError, match="2 metrics are named"):
            Metric(**CLARITY).push(overwrite=True)

    def test_overwriting_another_kind_is_refused(self, api):
        api.side_effect = Platform(stored_score())
        with pytest.raises(ValueError, match="another kind"):
            Metric(**CLARITY).push(overwrite=True)

    def test_renaming_to_a_taken_name_is_refused_each_time(self, api):
        api.side_effect = platform = Platform(stored(), stored(id="other", name="Tone"))
        metric = Metrics.pull(name="Clarity")
        metric.name = "Tone"
        for _ in range(2):
            with pytest.raises(ValueError, match="can't be renamed to 'Tone'"):
                metric.push()
        metric.name = "Brevity"
        metric.push()
        assert platform.sent[0][1]["name"] == "Brevity"

    def test_a_saved_metric_is_pushed_again(self, api):
        api.side_effect = platform = Platform()
        metric = Metric(**CLARITY)
        metric.push()
        platform.records.append(stored())
        metric.push()
        assert [method for method, _ in platform.sent] == ["POST", "PUT"]

    def test_a_rule(self, api):
        api.side_effect = platform = Platform(stored("FieldRule", name="Fast"))
        rule = FieldRule(field="duration_ms", op="<", value=1000, target="turn", name="Fast")
        with pytest.raises(ValueError, match="already exists"):
            rule.push()
        rule.push(overwrite=True)
        assert platform.sent[0][0] == "PUT"


class TestReferenceAnswer:
    """``requires_ground_truth``: whether it judges only tests with an expected response."""

    @pytest.mark.parametrize("settings", [CLARITY, SCORED])
    def test_it_is_saved_read_and_changed(self, api, settings):
        api.side_effect = platform = Platform()
        Metric(**settings, requires_ground_truth=True).push()
        ((_, body),) = platform.sent
        assert body["ground_truth_required"] is True

        record = {**stored(body["class_name"]), **body, "backend_type": None, "metric_type": None}
        platform.records.append(record)
        metric = Metrics.pull(name=body["name"])
        assert metric.requires_ground_truth is True
        metric.description = "Changed"
        metric.push()
        metric.requires_ground_truth = False
        metric.push()
        assert [b["ground_truth_required"] for _, b in platform.sent] == [True, True, False]

    @pytest.mark.parametrize("make", [Metric, Judge])
    def test_it_is_off_unless_asked_for(self, api, make):
        api.side_effect = platform = Platform()
        metric = make(**CLARITY, model=FakeJudgeModel("clear"))
        metric.push()
        assert platform.sent[0][1]["ground_truth_required"] is False
        assert metric.evaluate(input="q", output="a").score == "clear"

    def test_other_kinds_leave_the_stored_one_alone(self, api):
        api.side_effect = platform = Platform()
        GoalAchievementJudge(name="Goal").push()
        assert "ground_truth_required" not in platform.sent[0][1]

    def test_a_target_without_one_is_refused(self):
        with pytest.raises(ValueError, match="must be 'turn' or 'run', not 'conversation'"):
            Metric(**CLARITY, target="conversation", requires_ground_truth=True)
        with pytest.raises(ValueError, match="must be True or False, not 'yes'"):
            Metric(**CLARITY, requires_ground_truth="yes")


class TestModelSavedWithTheMetric:
    @pytest.fixture(autouse=True)
    def openai_key(self, monkeypatch):
        monkeypatch.setenv("OPENAI_API_KEY", "sk-test")

    @pytest.fixture
    def model(self):
        return Model(id="m-1", name="Judge", provider="openai", model_name="gpt-4o", key="sk")

    def test_it_is_saved_and_judges_here_too(self, api, model):
        api.side_effect = platform = Platform()
        metric = Metric(**CLARITY, model=model)
        assert metric.model.get_model_name() == "OpenAILLM: openai/gpt-4o"
        metric.push()
        assert platform.sent[0][1]["model_id"] == metric.model_id == "m-1"

    def test_a_model_named_by_text_is_not(self, api):
        api.side_effect = platform = Platform()
        Metric(**CLARITY, model="openai/gpt-4o").push()
        assert platform.sent[0][1]["model_id"] is None

    def test_changing_and_clearing_it(self, api, model):
        api.side_effect = platform = Platform(stored(model_id="m-0"))
        metric = Metrics.pull(name="Clarity")
        assert metric.model_id == "m-0"
        metric.push()
        metric.model = "openai/gpt-4o"  # only here
        metric.push()
        metric.model = model
        metric.push()
        metric.model = None
        metric.push()
        bodies = [body for _, body in platform.sent]
        assert ["model_id" in body for body in bodies] == [False, False, True, True]
        assert [body["model_id"] for body in bodies[2:]] == ["m-1", None]

    def test_a_copy_keeps_it(self, api):
        api.side_effect = platform = Platform(stored(model_id="m-0"))
        metric = deepcopy(Metrics.pull(name="Clarity"))
        metric.id, metric.name = None, "Copy"
        metric.push()
        assert platform.sent[0][0] == "POST"
        assert platform.sent[0][1]["model_id"] == "m-0"

    def test_one_not_saved_yet_is_refused(self, api, model):
        api.side_effect = Platform()
        model.id = None
        with pytest.raises(ValueError, match="'Judge' is not saved yet"):
            Metric(**CLARITY, model=model).push()

    def test_one_this_machine_has_no_key_for(self, api, monkeypatch):
        monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
        api.side_effect = platform = Platform()
        model = Model(id="m-1", name="Judge", provider="anthropic", model_name="claude")
        metric = Metric(**CLARITY, model=model)
        metric.push()
        assert platform.sent[0][1]["model_id"] == "m-1"
        reason = metric.evaluate(input="q", output="a").details["reason"]
        assert "ANTHROPIC_API_KEY is not set" in reason and "Test runs" in reason

    def test_an_embedding_model_is_refused(self, model):
        model.model_name, model.model_type = "text-embedding-3-small", "embedding"
        with pytest.raises(ValueError, match="can't judge with"):
            Metric(**CLARITY, model=model)

    def test_a_pulled_model_knows_its_provider(self, api):
        api.return_value = response(
            [{"id": "m-1", "name": "J", "model_name": "x", "provider_type": {"type_value": "jev"}}]
        )
        assert Models.pull(name="J").provider == "jev"


class TestClearing:
    """The API reads a null in an update as "not sent", so clearing sends something else."""

    @pytest.mark.parametrize(
        "field",
        ["description", "evaluation_steps", "reasoning", "evaluation_examples", "explanation"],
    )
    def test_text(self, api, field):
        api.return_value = response([stored(**{field: "old"})])
        metric = Metrics.pull(name="Clarity")
        setattr(metric, field, None)
        metric.push()
        assert api.call_args.kwargs["json"][field] == ""

    def test_the_target_and_trace_length_go_back_to_their_defaults(self, api):
        api.return_value = response({"id": METRIC_ID})
        metric = Metric(
            **CLARITY, target="conversation", judge_input="trace", trace_text_max_chars=5000
        )
        metric.push()
        metric.target = metric.trace_text_max_chars = None
        metric.push()
        config = api.call_args.kwargs["json"]["config"]
        assert (config["target"], config["trace_text_max_chars"]) == ({"on": "turn"}, 40_000)


class TestWarnings:
    def test_what_the_platform_noticed_is_shown(self, api):
        api.return_value = response(
            {"id": METRIC_ID, "warnings": ["No recent span carries app.tier"]}
        )
        with pytest.warns(UserWarning, match="No recent span carries app.tier") as shown:
            Metric(**CLARITY).push()
        assert shown[0].filename == __file__

    def test_a_trace_length_without_reading_the_trace(self):
        with pytest.warns(UserWarning, match='Add judge_input="trace"') as shown:
            Metric(**CLARITY, trace_text_max_chars=5000)
        assert shown[0].filename == __file__


TRACE = Trace.from_response(
    "Refund order 42",
    "I'm sorry, I can't help with that.",
    tool_calls=[
        {"name": "issue_refund", "arguments": {"order": 42}, "output": "ok"},
        {"name": "send_mail", "arguments": {}, "output": "sent"},
    ],
)
TARGETS_TO_JUDGE = [
    "turn",
    "conversation",
    "run",
    "tool_call",
    "retrieval",
    "model_call",
    "agent",
    "guardrail",
    "effect",
    {"on": "tool_call", "name": "issue_refund"},
    {"on": "tool_call", "aggregate": "any"},
    {"on": "tool_call", "aggregate": "share", "min_share": 0.5},
    Target.spans(kind="tool_call", where=[("name", "==", "send_mail")]),
]


class TestOnTraces:
    """``Metric`` judges a trace as the judge classes do, also after it is stored and read."""

    def test_every_target_is_tried(self):
        assert {kind.value for kind in TargetKind} - {"span"} <= {
            target for target in TARGETS_TO_JUDGE if isinstance(target, str)
        }

    @pytest.mark.parametrize("judge_input", ["input_output", "trace"])
    @pytest.mark.parametrize("target", TARGETS_TO_JUDGE, ids=str)
    @pytest.mark.parametrize(
        "settings, judge, score", [(CLARITY, Judge, "clear"), (SCORED, Judge, 7)]
    )
    def test_same_verdict_and_prompts(self, api, settings, judge, score, target, judge_input):
        settings = {**settings, "target": target, "judge_input": judge_input}
        metric, direct = Metric(**settings), judge(**settings)
        api.return_value = response({"id": METRIC_ID})
        metric.push()
        body = api.call_args.kwargs["json"]
        api.return_value = response([{**stored(judge.__name__), **body}])
        pulled = Metrics.pull(name="Clarity")

        seen = []
        for each in (metric, direct, pulled):
            each.model = FakeJudgeModel(score)
            result = each.evaluate(trace=TRACE)
            seen.append((result.score, result.details, each.model.prompt))
        assert seen[0] == seen[1] == seen[2]

    def test_a_framework_metric_keeps_its_target(self, api):
        class Detector(BaseMetric):
            def __init__(self):
                super().__init__(MetricConfig(name="d"), model=FakeJudgeModel(1))
                self.outputs = []

            def evaluate(self, input="", output=""):
                self.outputs.append(output)
                return MetricResult(score=1.0, details={"is_successful": True})

        detector = Detector()
        record = stored("X", backend="garak", config={"target": {"on": "tool_call"}})
        api.return_value = response([record])
        (metric,) = Metrics.all()
        with patch("rhesis.sdk.metrics.factory.MetricFactory.create", return_value=detector):
            result = metric.evaluate(trace=TRACE)
        assert detector.outputs == ["ok", "sent"]
        assert len(result.details["spans"]) == 2

    @pytest.mark.parametrize(
        "target, problem",
        [
            ({"on": "tool_cal"}, "'tool_cal' is not a target"),
            ({"on": "tool_call", "nme": "x"}, "no nme"),
            ({"on": "conversation", "name": "x"}, "name only narrow"),
            ({"on": "tool_call", "aggregate": "share"}, "min_share goes with"),
            ({"on": "tool_call", "aggregate": "share", "min_share": 90}, "min_share: "),
            ({"on": "span"}, "needs conditions"),
            ({"on": "span", "where": [{"field": "status", "op": "~"}]}, "op must be one of"),
            ("", "target must be a name"),
            ({}, "target must be a name"),
            (["turn"], "target must be a name"),
            (object(), "target must be a name"),
        ],
    )
    def test_a_wrong_target_in_plain_words(self, target, problem):
        with pytest.raises(ValueError) as refused:
            Metric(**CLARITY, target=target)
        assert problem in str(refused.value)
        assert "pydantic" not in str(refused.value)


class TestKindsMadeOnThePlatform:
    @pytest.mark.parametrize("kind", [ToolCallTrajectory, ResponseRule])
    def test_push_and_use_say_so(self, kind):
        metric = kind()
        with pytest.raises(NotImplementedError, match="on the platform"):
            metric.push()
        with pytest.raises(ValueError, match="Create it on the platform"):
            resolve_metric_id(metric)

    def test_a_stored_one_refuses_changes_it_would_ignore(self, api):
        api.return_value = response([stored("DeepEvalBias", backend="deepeval")])
        (metric,) = Metrics.all()
        with pytest.raises(AttributeError, match="Change it on the platform"):
            metric.threshold = 0.9
        with pytest.raises(NotImplementedError, match="DeepEvalBias"):
            metric.push()
        assert copy.deepcopy(metric).id == METRIC_ID

    def test_from_dict_names_a_kind_it_cannot_load(self):
        with pytest.raises(NotImplementedError, match="FieldRule"):
            Metric.from_dict({"class_name": "FieldRule"})

    def test_a_class_of_your_own_that_sets_nothing_up(self):
        class Bare(BaseMetric):
            def __init__(self):
                self.explanation = "mine"

            def evaluate(self, output=None):
                return MetricResult(score=1.0)

        with pytest.raises(ValueError, match="not saved yet"):
            resolve_metric_id(Bare())
        assert Bare().explanation == "mine"

    def test_rescoring_takes_a_list(self, api):
        for one in ("Clarity", Metric(**CLARITY)):
            with pytest.raises(TypeError, match="takes a list"):
                Traces.rescore(project_id="p", metrics=one)
        api.assert_not_called()


class TestEveryListedMetric:
    @pytest.mark.parametrize(
        "record", [stored(), stored("DeepEvalBias", backend="deepeval"), stored("FieldRule")]
    )
    def test_prints_short_and_lists_its_annotations(self, api, record):
        api.return_value = response([record])
        (metric,) = Metrics.all()
        assert repr(metric) == (
            f"Metric(name='Clarity', class_name={record['class_name']!r}, id={METRIC_ID!r})"
        )
        with patch("rhesis.sdk.entities.annotation.Annotations.for_metric") as for_metric:
            metric.get_annotations()
        for_metric.assert_called_once_with(METRIC_ID)


class TestSavingToAFile:
    @pytest.mark.parametrize("settings", [CLARITY, SCORED])
    def test_it_comes_back_the_same(self, settings):
        metric = Metric(**settings, target="conversation")
        again = Metric.from_dict(json.loads(json.dumps(metric.to_dict())))
        assert type(again) is type(metric)
        assert again.to_dict() == metric.to_dict()

    @pytest.mark.parametrize("config", [CLARITY, {"class_name": "Nope"}])
    def test_something_else_is_refused(self, config):
        with pytest.raises(ValueError, match="to_dict"):
            Metric.from_dict(config)


class TestEditing:
    def test_a_changed_setting_is_saved(self, api):
        api.return_value = response([stored_score(max_score=10, min_score=0)])
        metric = Metrics.pull(name="Clarity")
        metric.evaluation_prompt = "Is it very clear?"
        metric.threshold = 8
        metric.target = "conversation"
        metric.push()
        body = api.call_args.kwargs["json"]
        assert api.call_args.kwargs["method"] == "PUT"
        assert (body["evaluation_prompt"], body["threshold"]) == ("Is it very clear?", 8)
        assert body["config"]["target"] == {"on": "conversation"}
        assert metric.to_config().threshold == 8

    @pytest.mark.parametrize(
        "record, change",
        [
            (stored_score(), {"threshold": 99}),
            (stored(), {"passing_categories": ["great"]}),
        ],
    )
    def test_a_wrong_change_is_refused_before_saving(self, api, record, change):
        api.return_value = response([record])
        metric = Metrics.pull(name="Clarity")
        for key, value in change.items():
            setattr(metric, key, value)
        api.reset_mock()
        with pytest.raises(ValueError):
            metric.push()
        api.assert_not_called()

    def test_the_config_can_be_edited_too(self, api):
        api.return_value = response([stored()])
        metric = Metrics.pull(name="Clarity")
        metric.config.evaluation_prompt = "From the config"
        metric.description = "From the attribute"
        metric.push()
        body = api.call_args.kwargs["json"]
        assert body["evaluation_prompt"] == "From the config"
        assert body["description"] == "From the attribute"

    def test_a_second_edit_is_saved(self, api):
        api.return_value = response([stored()])
        metric = Metrics.pull(name="Clarity")
        for prompt in ("First", "Second"):
            metric.evaluation_prompt = prompt
            metric.push()
            assert api.call_args.kwargs["json"]["evaluation_prompt"] == prompt

    def test_a_rule_saves_its_new_name(self, api):
        api.return_value = response({"id": METRIC_ID})
        rule = FieldRule(field="duration_ms", op="<=", value=5000)
        rule.name, rule.value = "Fast", 100
        rule.push()
        body = api.call_args.kwargs["json"]
        assert (body["name"], body["config"]["value"]) == ("Fast", 100)


class TestEveryMetricIsAMetric:
    def test_ready_made_metrics(self):
        for metric in (
            Judge(evaluation_prompt="x"),
            GoalAchievementJudge(),
            TrajectoryJudge(),
            ToolCallTrajectory(),
            FieldRule(field="duration_ms", op="<=", value=5000),
        ):
            assert isinstance(metric, Metric)

    def test_base_classes(self):
        assert issubclass(BaseMetric, Metric)
        assert issubclass(ConversationalMetricBase, Metric)

    def test_own_classes_still_work(self):
        from rhesis.sdk.metrics import MetricConfig

        class Mine(BaseMetric):
            REQUIRES_MODEL = False

            def __init__(self, limit):
                super().__init__(MetricConfig(name="mine"))
                self.limit = limit

            def set_model(self, model):
                return None

            def evaluate(self, output):
                return MetricResult(score=float(len(output) < self.limit))

        metric = copy.copy(Mine(5))
        assert isinstance(metric, Metric)
        assert metric.evaluate(output="abc").score == 1.0

    def test_an_unfinished_class_is_still_refused(self):
        class Unfinished(BaseMetric):
            pass

        with pytest.raises(TypeError, match="abstract"):
            Unfinished(None)

    def test_signatures_stay_readable(self):
        assert "evaluation_prompt" in inspect.signature(Judge).parameters
        assert "self" not in inspect.signature(Judge).parameters
        assert {"name", "categories", "threshold"} <= set(inspect.signature(Metric).parameters)


class TestFinding:
    @pytest.mark.parametrize(
        "record, cls",
        [
            (stored(), Judge),
            (stored_score(min_score=0, max_score=10, threshold=7), Judge),
            (stored("GoalAchievementJudge", threshold=0.7), GoalAchievementJudge),
            (stored("TrajectoryJudge", backend="rhesis"), TrajectoryJudge),
            (
                stored("ToolCallTrajectory", backend="rhesis", config={"match": "exact"}),
                ToolCallTrajectory,
            ),
            (stored("ResponseRule", backend="rhesis", config={"match": "contains"}), ResponseRule),
            (
                stored(
                    "FieldRule",
                    backend="rhesis",
                    config={
                        "field": "duration_ms",
                        "op": "<=",
                        "value": 5,
                        "target": {"on": "run"},
                    },
                ),
                FieldRule,
            ),
            # A metric created without a class is a judge.
            (stored(class_name=None, threshold=0.5), Judge),
        ],
    )
    def test_each_comes_back_as_its_own_kind(self, api, record, cls):
        api.return_value = response([record])
        metric = Metrics.pull(name="Clarity")
        assert type(metric) is cls
        assert metric.score_type == (
            "numeric" if cls in (FieldRule, ResponseRule) else record["score_type"]
        )
        assert (metric.id, metric.name) == (METRIC_ID, "Clarity")

    def test_settings_and_target_come_back(self, api):
        api.return_value = response(
            stored(
                "ToolCallTrajectory",
                backend="rhesis",
                config={"match": "exact", "target": {"on": "run"}, "target_note": "a note"},
            )
        )
        metric = Metrics.pull(id=METRIC_ID)
        assert metric.match == "exact"
        assert metric.target == {"on": "run"}

    def test_all_reads_every_page(self, api):
        records = [{**stored(), "id": f"id-{n}", "name": f"m{n}"} for n in range(230)]

        def page(**kwargs):
            params = kwargs["params"]
            return response(records[params["skip"] : params["skip"] + params["limit"]])

        api.side_effect = page
        metrics = Metrics.all(filter="name ne 'x'")
        assert [m.id for m in metrics] == [r["id"] for r in records]
        assert all(c.kwargs["params"]["$filter"] == "name ne 'x'" for c in api.call_args_list)
        assert all(c.kwargs["params"]["limit"] <= 100 for c in api.call_args_list)

    def test_a_name_with_an_apostrophe_is_found(self, api):
        api.return_value = response([stored(name="User's tone")])
        Metrics.pull(name="User's tone")
        assert api.call_args.kwargs["params"]["$filter"] == "tolower(name) eq 'user''s tone'"

    def test_two_with_one_name_are_told_apart_by_id(self, api):
        api.return_value = response([stored(), stored(id=OTHER_ID)])
        with pytest.raises(ValueError, match=f"{METRIC_ID}.*{OTHER_ID}"):
            Metrics.pull(name="Clarity")

    def test_listing_loads_no_framework(self):
        code = f"""
import sys
from unittest.mock import MagicMock, patch
reply = MagicMock(); reply.json.return_value = [
    {stored("DeepEvalBias", backend="deepeval")!r},
    {stored("GarakDetectorMetric", backend="garak", id=OTHER_ID)!r},
]
from rhesis.sdk.metrics import Metric, Metrics
with patch("requests.request", return_value=reply):
    found = Metrics.all()
assert [type(m) for m in found] == [Metric, Metric], found
assert "deepeval" not in sys.modules and "garak" not in sys.modules
"""
        env = {**os.environ, "RHESIS_BASE_URL": "http://test:8000", "RHESIS_API_KEY": "k"}
        done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, env=env)
        assert done.returncode == 0, done.stderr


class TestMetricsThatOnlyThePlatformRuns:
    def test_a_code_metric_is_listed_and_says_where_it_runs(self, api):
        api.return_value = response([stored("my_check", backend="sdk")])
        (metric,) = Metrics.all()
        assert type(metric) is Metric
        assert (metric.id, metric.name, metric.backend) == (METRIC_ID, "Clarity", "sdk")
        assert "Clarity" in repr(metric)
        assert run_metric(metric) == {"id": METRIC_ID, "name": "Clarity"}
        with pytest.raises(RuntimeError, match="test_set.execute"):
            metric.evaluate(input="q", output="a")

    def test_settings_its_class_refuses_do_not_break_the_list(self, api):
        api.return_value = response([stored(categories=["only one"]), stored(id=OTHER_ID)])
        broken, fine = Metrics.all()
        assert (type(broken), type(fine)) == (Metric, Judge)
        with pytest.raises(ValueError, match="at least 2"):
            broken.evaluate(input="q", output="a")

    def test_a_framework_metric_runs_when_asked(self, api):
        record = stored("DeepEvalBias", backend="deepeval", threshold=0.3, config=None)
        api.return_value = response([record])
        metric = Metrics.pull(name="Clarity")

        class Bias:
            def evaluate(self, input="", output=""):
                return MetricResult(score=1.0)

        with patch(
            "rhesis.sdk.metrics.factory.MetricFactory.create", return_value=Bias()
        ) as create:
            assert metric.evaluate(input="q", output="a").score == 1.0
            metric.evaluate(input="q", output="a")
        create.assert_called_once()
        assert create.call_args.args == ("deepeval", "DeepEvalBias")
        assert create.call_args.kwargs["threshold"] == 0.3


class TestUsing:
    @pytest.fixture
    def metric(self, api):
        api.return_value = response([stored()])
        found = Metrics.pull(name="Clarity")
        api.reset_mock()
        return found

    @pytest.fixture
    def test_set(self):
        return TestSet(id="ts-1", name="s", description="d", short_description="d")

    def test_on_a_test_set(self, api, metric, test_set):
        api.return_value = response([stored()])
        assert [m.name for m in test_set.add_metric(metric)] == ["Clarity"]
        assert api.call_args.kwargs["url"].endswith(f"/test_sets/ts-1/metrics/{METRIC_ID}")
        test_set.remove_metrics([metric])
        assert api.call_args.kwargs["method"] == "DELETE"
        assert api.call_count == 2  # the id is known, so nothing is looked up

    def test_on_a_requirement_by_object_name_or_id(self, api, metric):
        requirement = Requirement(id="r-1", name="Clear")
        api.return_value = response([stored()])
        for reference in (metric, "Clarity", METRIC_ID, {"id": METRIC_ID}):
            requirement.add_metric(reference)
            assert api.call_args.kwargs["url"].endswith(f"/requirements/r-1/metrics/{METRIC_ID}")
        requirement.remove_metric(metric_id=METRIC_ID)
        assert api.call_args.kwargs["method"] == "DELETE"

    def test_get_metrics_returns_metrics(self, api, test_set):
        api.return_value = response([stored(), stored("my_check", backend="sdk")])
        for owner in (test_set, Requirement(id="r-1", name="Clear")):
            first, second = owner.get_metrics()
            assert type(first) is Judge
            assert type(second) is Metric

    def test_in_a_run_and_a_rescore(self, api, metric, test_set):
        assert test_set._resolve_metrics([metric, {"id": OTHER_ID, "target": "retrieval"}]) == [
            {"id": METRIC_ID, "name": "Clarity"},
            {"id": OTHER_ID, "name": OTHER_ID, "target": "retrieval"},
        ]
        api.return_value = response({})
        try:
            Traces.rescore(project_id="p", metrics=[metric])
        except Exception:
            pass  # only the request matters here
        assert api.call_args.kwargs["json"]["metric_ids"] == [METRIC_ID]

    def test_one_never_saved_is_refused(self, test_set):
        with pytest.raises(ValueError, match=r"'Clarity'.*push\(\)"):
            test_set.add_metric(Metric(**CLARITY))

    def test_a_name_two_metrics_share_is_refused(self, api):
        api.return_value = response([stored(), stored(id=OTHER_ID)])
        with pytest.raises(ValueError, match=f"{METRIC_ID}.*{OTHER_ID}"):
            resolve_metric_id("Clarity")

    def test_delete(self, api, metric):
        api.return_value = response({})
        assert metric.delete() is True
        assert api.call_args.kwargs["method"] == "DELETE"
        assert api.call_args.kwargs["url"].endswith(f"/metrics/{METRIC_ID}")

        # The API answers 404 for an unknown metric and 410 for a deleted one.
        for status in (404, 410):
            gone = requests.HTTPError(response=MagicMock(status_code=status))
            api.return_value.raise_for_status.side_effect = gone
            assert metric.delete() is False

    def test_delete_needs_a_saved_metric(self):
        with pytest.raises(ValueError, match="not saved"):
            Metric(**CLARITY).delete()
