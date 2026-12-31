"""The rules every test meets, whatever its shape."""

import dataclasses
import json
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from rhesis.sdk.metrics.base import MetricConfig
from rhesis.sdk.metrics.targets import Target, TargetKind
from rhesis.sdk.spec import (
    Expect,
    Message,
    MessageRole,
    ReplyExpect,
    Simulation,
    TestMetric,
    TestSpec,
    spec_problems,
)
from rhesis.sdk.spec.examples import EXAMPLES, dumped, schema

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures"


def user(content: str, **more) -> Message:
    return Message(role=MessageRole.USER, content=content, **more)


def assistant(content: str, **more) -> Message:
    return Message(role=MessageRole.ASSISTANT, content=content, **more)


def _problem(**spec) -> str:
    with pytest.raises(ValidationError) as caught:
        TestSpec(**spec)
    return str(caught.value)


def _refused(data: dict) -> str:
    with pytest.raises(ValidationError) as caught:
        TestSpec.model_validate(data)
    return str(caught.value)


class TestEveryShapeIsATest:
    """Regenerate the fixture files from ``dumped()`` and ``schema()`` when a shape changes."""

    def test_the_fixture_file_holds_every_example(self):
        assert json.loads((FIXTURES / "test_shapes.json").read_text()) == dumped()

    @pytest.mark.parametrize("name", list(EXAMPLES))
    def test_each_fixture_reads_back_as_its_example(self, name):
        fixture = json.loads((FIXTURES / "test_shapes.json").read_text())[name]
        assert TestSpec.model_validate(fixture) == EXAMPLES[name]()

    def test_the_schema_file_matches_the_model(self):
        assert json.loads((FIXTURES / "test_spec.schema.json").read_text()) == schema()

    def test_has_simulation_follows_the_simulation(self):
        assert not EXAMPLES["script"]().has_simulation
        assert EXAMPLES["opening_then_simulation"]().has_simulation

    def test_history_is_not_sent(self):
        spec = EXAMPLES["given_history"]()
        assert spec.has_history
        assert spec.history_places == [0, 1]
        assert spec.sent_places == [2]
        assert spec.written_reply(1) == "Done. Anything else?"
        assert spec.written_reply(2) is None

    def test_a_test_without_assistant_messages_has_no_history(self):
        spec = EXAMPLES["script"]()
        assert not spec.has_history
        assert spec.sent_places == [0, 1, 2]


class TestRuleOneMessagesOrASimulation:
    def test_an_empty_test_is_refused(self):
        assert "at least one message, or a simulation" in _problem()

    def test_a_simulation_needs_a_goal(self):
        assert "a simulation needs a goal" in _problem(simulation=Simulation())

    def test_a_blank_goal_is_no_goal(self):
        assert "a simulation needs a goal" in _problem(simulation=Simulation(goal="   "))

    def test_history_then_a_simulation_is_allowed(self):
        TestSpec(
            messages=[user("Hi"), assistant("Hello, how can I help?")],
            simulation=Simulation(goal="Get a refund"),
        )


class TestRuleTwoOrder:
    def test_the_first_message_is_the_users(self):
        problem = _problem(messages=[assistant("Hello"), user("Hi")])
        assert "messages[0]: the first message is the user's" in problem

    def test_two_assistant_messages_in_a_row_are_refused(self):
        problem = _problem(
            messages=[user("Hi"), assistant("Hello"), assistant("Still here"), user("Ok")]
        )
        assert "messages[2]: two assistant messages in a row" in problem

    def test_two_user_messages_in_a_row_are_allowed(self):
        TestSpec(messages=[user("Hi"), user("Are you there?")])

    def test_without_a_simulation_the_last_message_is_the_users(self):
        problem = _problem(messages=[user("Hi"), assistant("Hello")])
        assert "without a simulation the last message is the user's" in problem

    def test_with_a_simulation_the_last_message_may_be_the_assistants(self):
        TestSpec(
            messages=[user("Hi"), assistant("Hello")],
            simulation=Simulation(goal="Book a table"),
        )

    def test_a_user_message_says_something(self):
        assert "messages[0].content: a user message says something" in _problem(
            messages=[user("   ")]
        )

    def test_a_message_is_kept_as_written(self):
        assert user(" .- \n").content == " .- \n"

    def test_an_assistant_message_may_be_empty(self):
        spec = TestSpec(messages=[user("Hi"), assistant(""), user("Hello?")])
        assert spec.history_places == [0]

    def test_user_messages_are_capped(self):
        with pytest.raises(ValidationError):
            TestSpec(messages=[user(str(i)) for i in range(51)])


class TestRuleThreeFiles:
    def test_a_file_sits_on_one_message(self):
        file_id = uuid4()
        problem = _problem(messages=[user("One", files=[file_id]), user("Two", files=[file_id])])
        assert f"messages[1].files: file {file_id} is already on messages[0]" in problem

    def test_files_go_on_user_messages(self):
        problem = _problem(messages=[user("Hi"), assistant("Here", files=[uuid4()]), user("Ok")])
        assert "messages[1].files: files go on user messages" in problem

    def test_a_history_message_can_carry_files(self):
        TestSpec(
            messages=[user("Here's my receipt", files=[uuid4()]), assistant("Thanks"), user("?")]
        )


class TestRuleFourReplies:
    def test_replies_are_held_by_place(self):
        spec = EXAMPLES["script"]()
        assert spec.expect.reply(0).response is None
        assert spec.expect.reply(2).response.startswith("The booking is confirmed")
        assert spec.expect.reply(7) == ReplyExpect()

    def test_places_count_history_messages(self):
        spec = TestSpec(
            messages=[user("One"), assistant("Written"), user("Two")],
            expect=Expect(replies=[ReplyExpect(), ReplyExpect(response="Checked")]),
        )
        assert spec.expectations().reply(1).response == "Checked"

    def test_a_history_messages_reply_expects_nothing(self):
        problem = _problem(
            messages=[user("Hi"), assistant("Hello"), user("Ok")],
            expect=Expect(replies=[ReplyExpect(response="Hello")]),
        )
        assert "expect.replies[0]: user message 0 is history" in problem

    def test_no_more_replies_than_user_messages(self):
        problem = _problem(
            messages=[user("Hi")],
            expect=Expect(replies=[ReplyExpect(), ReplyExpect(response="x")]),
        )
        assert "expect.replies: 2 items for 1 user messages" in problem

    def test_an_empty_reply_list_entry_says_nothing(self):
        assert not ReplyExpect().says_anything()
        assert ReplyExpect(tool_calls=[]).says_anything()

    def test_every_problem_is_named_at_once(self):
        problems = spec_problems(
            TestSpec.model_construct(
                messages=[assistant("Hello"), assistant("Again")],
                simulation=None,
                expect=Expect(replies=[ReplyExpect(response="x")]),
                metrics=[],
            )
        )
        assert any("first message is the user's" in p for p in problems)
        assert any("two assistant messages in a row" in p for p in problems)
        assert any("expect.replies: 1 items for 0 user messages" in p for p in problems)


class TestOldShapeIsRefusedWithAHint:
    def test_turns(self):
        assert "turns: now messages" in _refused({"turns": [{"input": "Hi"}]})

    @pytest.mark.parametrize(
        "field, hint",
        [
            ("goal", "moved to simulation.goal"),
            ("restrictions", "moved to simulation.restrictions"),
            ("contract", "moved to simulation.contract"),
            ("response", "an expected response belongs on a reply, in expect.replies"),
        ],
    )
    def test_expect_fields_that_moved(self, field, hint):
        problem = _refused(
            {"messages": [{"role": "user", "content": "Hi"}], "expect": {field: "x"}}
        )
        assert f"expect.{field}: {hint}" in problem

    @pytest.mark.parametrize("field", ["min_turns", "max_turns"])
    def test_simulation_limits(self, field):
        problem = _refused({"simulation": {"goal": "g", field: 3}})
        assert f"simulation.{field}: renamed {field.replace('turns', 'messages')}" in problem

    def test_unknown_message_fields_are_refused(self):
        with pytest.raises(ValidationError):
            TestSpec.model_validate(
                {"messages": [{"role": "user", "content": "Hi", "reply": "old"}]}
            )


class TestRuleFiveMetrics:
    def test_metric_names_differ(self):
        problem = _problem(
            messages=[user("Hi")],
            metrics=[
                TestMetric(name="Tone", class_name="NumericJudge"),
                TestMetric(name="tone", class_name="NumericJudge"),
            ],
        )
        assert "two metrics share a name" in problem

    def test_metric_ids_differ(self):
        metric = TestMetric(name="Tone", class_name="NumericJudge")
        problem = _problem(
            messages=[user("Hi")],
            metrics=[metric, metric.model_copy(update={"name": "Other"})],
        )
        assert "two metrics share an id" in problem

    def test_names_are_compared_trimmed(self):
        problem = _problem(
            messages=[user("Hi")],
            metrics=[
                TestMetric(name="Tone", class_name="NumericJudge"),
                TestMetric(name="Tone ", class_name="NumericJudge"),
            ],
        )
        assert "two metrics share a name" in problem

    def test_a_blank_name_is_refused(self):
        with pytest.raises(ValidationError):
            TestMetric(name=" ", class_name="NumericJudge")

    def test_a_test_metric_has_every_setting_a_metric_config_has(self):
        # A test metric's target travels with the test, so it never follows a saved target.
        config_fields = {f.name for f in dataclasses.fields(MetricConfig)} - {"saved_target"}
        assert set(TestMetric.model_fields) == config_fields

    def test_a_metric_builds_the_config_project_metrics_use(self):
        metric = TestMetric(
            name="Turn 2 stays friendly",
            class_name="NumericJudge",
            threshold=0.7,
            target=Target(on=TargetKind.TURN, where=[("rhesis.turn.index", "==", 1)]),
        )
        config = metric.to_metric_config()
        assert config.class_name == "NumericJudge"
        assert config.id == str(metric.id)
        assert config.target["on"] == "turn"
        assert config.target["where"][0]["field"] == "rhesis.turn.index"


class TestLimits:
    def test_min_messages_above_max_messages_is_refused(self):
        with pytest.raises(ValidationError, match="min_messages cannot be above"):
            Simulation(goal="g", min_messages=9, max_messages=8)

    def test_no_limit_means_the_default_and_survives_a_reload(self):
        spec = TestSpec(simulation=Simulation(goal="g", max_messages=None))
        again = TestSpec.model_validate(spec.model_dump(mode="json", exclude_none=True))
        assert again.simulation.max_messages == spec.simulation.max_messages == 10

    def test_the_limit_is_capped(self):
        with pytest.raises(ValidationError):
            Simulation(goal="g", max_messages=51)


def test_a_test_metric_can_only_name_what_a_judge_can_be_given():
    metric = {"name": "Same", "class_name": "CategoricalJudge"}
    message = {"role": "user", "content": "Hi"}

    with pytest.raises(ValidationError, match="not something a judge can be given"):
        TestSpec(messages=[message], metrics=[{**metric, "evaluation_prompt": "Is {{ x }} ok?"}])
    with pytest.raises(ValidationError, match="TrajectoryJudge can't be given"):
        path = {**metric, "class_name": "TrajectoryJudge"}
        question = "Fits {{ expected.response }}?"
        TestSpec(messages=[message], metrics=[{**path, "evaluation_prompt": question}])
