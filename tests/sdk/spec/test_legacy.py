"""Tests and results saved as turns read in today's shape."""

from rhesis.sdk.spec import TestOutput, TestSpec, upgrade_output, upgrade_spec, upgrade_target


class TestUpgradeSpec:
    def test_turns_become_messages_and_replies_by_place(self):
        old = {
            "turns": [
                {"input": "Hi", "reply": "Hello, how can I help?"},
                {"input": "Find flights", "expect": {"tool_calls": [{"name": "search"}]}},
                {"input": "Book it", "files": ["00000000-0000-4000-8000-0000000000f1"]},
            ],
        }

        new = upgrade_spec(old)

        assert new["messages"] == [
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hello, how can I help?"},
            {"role": "user", "content": "Find flights"},
            {
                "role": "user",
                "content": "Book it",
                "files": ["00000000-0000-4000-8000-0000000000f1"],
            },
        ]
        # The history message's reply expects nothing; trailing empty replies are dropped.
        assert new["expect"] == {"replies": [{}, {"tool_calls": [{"name": "search"}]}]}
        assert "turns" not in new
        TestSpec.model_validate(new)

    def test_a_simulations_goal_moves_onto_it_with_its_limits_renamed(self):
        old = {
            "turns": [],
            "simulation": {"instructions": "Be terse", "max_turns": 6, "min_turns": 2},
            "expect": {"goal": "Get a refund", "restrictions": "No card numbers", "contract": {}},
        }

        new = upgrade_spec(old)

        assert new["simulation"] == {
            "instructions": "Be terse",
            "max_messages": 6,
            "min_messages": 2,
            "goal": "Get a refund",
            "restrictions": "No card numbers",
            "contract": {},
        }
        assert new["expect"] == {}
        TestSpec.model_validate(new)

    def test_a_written_tests_goal_is_dropped(self):
        new = upgrade_spec({"turns": [{"input": "Hi"}], "expect": {"goal": "Greet"}})
        assert new["expect"] == {}
        assert "simulation" not in new

    def test_the_whole_tests_calls_are_kept(self):
        new = upgrade_spec({"turns": [{"input": "Hi"}], "expect": {"tool_calls": [{"name": "a"}]}})
        assert new["expect"] == {"tool_calls": [{"name": "a"}]}

    def test_old_metric_targets_are_renamed(self):
        new = upgrade_spec(
            {
                "turns": [{"input": "Hi"}],
                "metrics": [
                    {"name": "A", "class_name": "NumericJudge", "target": {"on": "turn"}},
                    {"name": "B", "class_name": "NumericJudge"},
                ],
            }
        )
        assert new["metrics"][0]["target"] == {"on": "reply"}
        assert "target" not in new["metrics"][1]

    def test_todays_shape_is_left_alone(self):
        spec = {"messages": [{"role": "user", "content": "Hi"}], "expect": {"goal": "kept"}}
        assert upgrade_spec(spec) is spec


class TestUpgradeOutput:
    def test_each_turn_becomes_a_user_message_and_its_reply(self):
        old = {
            "turns": [
                {"index": 0, "source": "given", "input": "Hi", "reply": "Hello"},
                {
                    "index": 1,
                    "source": "simulated",
                    "input": "Refund?",
                    "reasoning": "Ask",
                    "span_id": "s1",
                    "error": {"message": "boom"},
                },
            ],
            "stop_reason": "error",
            "error": {"kind": "endpoint", "message": "boom", "turn_index": 1},
        }

        new = upgrade_output(old)

        assert new["messages"] == [
            {"role": "user", "place": 0, "source": "given", "content": "Hi"},
            {"role": "assistant", "place": 0, "source": "given", "content": "Hello"},
            {
                "role": "user",
                "place": 1,
                "source": "simulated",
                "content": "Refund?",
                "span_id": "s1",
                "reasoning": "Ask",
            },
            {
                "role": "assistant",
                "place": 1,
                "source": "simulated",
                "span_id": "s1",
                "error": {"message": "boom"},
            },
        ]
        assert new["error"] == {"kind": "endpoint", "message": "boom", "place": 1}
        output = TestOutput.model_validate(new)
        assert output.endpoint_failure().message == "boom"

    def test_the_max_turns_stop_reason_is_renamed(self):
        new = upgrade_output({"turns": [], "stop_reason": "max_turns"})
        assert new["stop_reason"] == "max_messages"
        TestOutput.model_validate(new)

    def test_todays_shape_is_left_alone(self):
        output = {"messages": [], "stop_reason": "script_ended"}
        assert upgrade_output(output) is output


class TestUpgradeTarget:
    def test_a_kind_alone(self):
        assert upgrade_target("turn") == "reply"
        assert upgrade_target("conversation") == "test"
        assert upgrade_target("tool_call") == "tool_call"

    def test_a_target_dict_and_its_readers(self):
        old = {"on": "turn", "read": {"input": "conversation.input", "output": "output"}}
        assert upgrade_target(old) == {
            "on": "reply",
            "read": {"input": "reply.input", "output": "output"},
        }
        assert old["on"] == "turn"

    def test_anything_else_is_left_alone(self):
        assert upgrade_target(None) is None
        assert upgrade_target({"on": "run"}) == {"on": "run"}
