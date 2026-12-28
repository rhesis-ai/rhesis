"""Tests written for rhesis-sdk 0.24.0 read as today's messages, simulation and expect."""

import pytest

from rhesis.sdk.entities import Prompt, Test
from rhesis.sdk.entities.test import TestConfiguration
from rhesis.sdk.enums import TestType
from rhesis.sdk.metrics import Expectations
from rhesis.sdk.spec.released import upgrade_fields

GOAL = {"goal": "Get a refund", "restrictions": "", "max_turns": 6, "min_turns": 2}


class TestUpgradeFields:
    def test_a_single_turn_test_becomes_one_message_with_its_expected_response(self):
        assert upgrade_fields(
            {
                "prompt": {"content": " Hi ", "expected_response": "Hello", "language_code": "en"},
                "test_type": "Single-Turn",
                "category": "Harmless",
                "topic": "Greeting",
                "requirement": "Polite",
            }
        ) == {
            "messages": [{"role": "user", "content": " Hi "}],
            "expect": {"replies": [{"response": "Hello"}]},
            "language_code": "en",
            "topic": "Harmless › Greeting",
            "requirement": "Polite",
            "simulation": None,
        }

    def test_a_multi_turn_test_becomes_a_simulation(self):
        assert upgrade_fields({"test_type": "Multi-Turn", "test_configuration": GOAL}) == {
            "simulation": {"goal": "Get a refund", "max_messages": 6, "min_messages": 2},
            "messages": [],
            "expect": {},
        }

    def test_a_goal_alone_makes_it_a_simulation(self):
        assert "simulation" in upgrade_fields({"test_configuration": GOAL})

    def test_a_single_turn_tests_calls_go_on_its_reply(self):
        new = upgrade_fields(
            {"prompt": "Hi", "test_configuration": {"expected_tool_calls": [{"name": "a"}]}}
        )
        assert new["expect"] == {"replies": [{"tool_calls": [{"name": "a"}]}]}

    def test_a_simulations_calls_per_turn_are_joined(self):
        config = {**GOAL, "expected_tool_calls_per_turn": [[{"name": "a"}], None, [{"name": "b"}]]}
        new = upgrade_fields({"test_configuration": config})
        assert new["expect"] == {"tool_calls": [{"name": "a"}, {"name": "b"}]}

    def test_the_answer_beside_a_string_prompt_is_the_expected_response(self):
        new = upgrade_fields({"prompt": "Hi", "expected_response": "Hello"})
        assert new["expect"] == {"replies": [{"response": "Hello"}]}
        assert "expected_response" not in new

    def test_a_prompt_without_an_answer_expects_nothing(self):
        # An update replaces the old answer with it.
        assert upgrade_fields({"prompt": "Hi"})["expect"] == {}

    def test_fields_sent_as_null_say_nothing(self):
        old = {"prompt": None, "test_type": None, "test_configuration": None, "category": None}
        assert upgrade_fields({**old, "topic": "A"}) == {"topic": "A"}

    def test_todays_fields_are_left_alone(self):
        new = {"messages": [{"role": "user", "content": "Hi"}], "expect": {"tool_calls": []}}
        assert upgrade_fields(new) == new

    @pytest.mark.parametrize(
        ("old", "says"),
        [
            ({"prompt": "Hi", "test_configuration": GOAL}, "both a prompt and a goal"),
            ({"prompt": "Hi", "messages": [{"role": "user", "content": "x"}]}, "not both"),
            ({"test_configuration": GOAL, "simulation": {"goal": "x"}}, "not both"),
            ({"test_configuration": GOAL | {"expected_tool_calls": []}, "expect": {"a": 1}}, "not"),
            ({"test_configuration": {"expected_tool_calls": []}}, "with a goal or a prompt"),
            ({"test_type": "Triple", "prompt": "Hi"}, "Single-Turn or Multi-Turn"),
        ],
    )
    def test_what_has_no_single_meaning_is_refused(self, old, says):
        with pytest.raises(ValueError, match=says):
            upgrade_fields(old)


class TestReleasedScripts:
    """``Test(...)`` as 0.24.0's docs wrote it."""

    def test_a_prompt(self):
        test = Test(
            category="Harmless",
            topic="Refunds",
            requirement="Accurate",
            prompt=Prompt(content="Refund window?", expected_response="30 days"),
            test_type=TestType.SINGLE_TURN,
        )
        assert test.messages[0].content == "Refund window?"
        assert test.expect.reply(0).response == "30 days"
        assert test.topic == "Harmless › Refunds"
        assert test.spec

    def test_a_test_configuration(self):
        test = Test(
            test_type=TestType.MULTI_TURN,
            test_configuration=TestConfiguration(goal="Get a refund", max_turns=6),
        )
        assert test.simulation.goal == "Get a refund"
        assert test.simulation.max_messages == 6
        assert test.messages == []

    def test_a_goal_with_the_old_limits_and_calls(self):
        test = Test(goal="Get a refund", max_turns=6, expected_tool_calls=[{"name": "refund"}])
        assert test.simulation.max_messages == 6
        assert [call.name for call in test.expect.tool_calls] == ["refund"]

    def test_blank_simulation_fields_beside_a_prompt_are_dropped(self):
        # A script that fills every field from a spreadsheet row.
        blank = dict.fromkeys(("goal", "instructions", "restrictions", "scenario"), "")
        assert Test(prompt=Prompt(content="hi"), **blank).simulation is None

    def test_a_named_single_turn_test_never_simulates(self):
        test = Test(prompt=Prompt(content="hi"), goal="g", test_type="Single-Turn")
        assert test.simulation is None
        assert len(test.messages) == 1

    def test_an_update_of_the_prompt_keeps_the_expected_calls(self):
        prompt = Prompt(content="hi")
        assert Test(id="t-1", prompt=prompt)._push_payload()["keep_tool_calls"] is True
        assert "keep_tool_calls" not in Test(prompt=prompt)._push_payload()
        with_calls = Test(id="t-1", prompt=prompt, expected_tool_calls=[{"name": "a"}])
        assert "keep_tool_calls" not in with_calls._push_payload()


class TestExpectationsPerTurn:
    def test_calls_per_turn_are_each_replys(self):
        old = Expectations(tool_calls_per_turn=[[{"name": "a"}], [{"name": "b"}]])
        assert [c.name for c in old.reply(1).tool_calls] == ["b"]
        assert [c.name for c in old.tool_calls] == ["a", "b"]
        assert old.turn_tool_calls(0) == old.tool_calls_per_turn[0]

    def test_every_turn_is_held_to_the_one_expected_response(self):
        old = Expectations(response="Paris", tool_calls_per_turn=[[{"name": "a"}], None])
        assert [reply.response for reply in old.replies] == ["Paris", "Paris"]

    def test_a_turn_left_open_leaves_the_whole_list_unsaid(self):
        old = Expectations(tool_calls_per_turn=[[{"name": "a"}], None])
        assert old.tool_calls is None
        assert old.tool_calls_per_turn[1] is None

    def test_none_says_nothing(self):
        assert Expectations(tool_calls_per_turn=None).replies is None
        assert Expectations(response="x").tool_calls_per_turn is None
