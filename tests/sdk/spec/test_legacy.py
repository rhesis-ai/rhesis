"""Tests saved as turns read in today's shape."""

from rhesis.sdk.spec import TestSpec, upgrade_spec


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

    def test_metrics_are_kept(self):
        new = upgrade_spec(
            {
                "turns": [{"input": "Hi"}],
                "metrics": [
                    {"name": "A", "class_name": "NumericJudge", "target": {"on": "turn"}},
                    {"name": "B", "class_name": "NumericJudge"},
                ],
            }
        )
        assert new["metrics"][0]["target"] == {"on": "turn"}
        assert "target" not in new["metrics"][1]

    def test_todays_shape_is_left_alone(self):
        spec = {"messages": [{"role": "user", "content": "Hi"}], "expect": {"goal": "kept"}}
        assert upgrade_spec(spec) is spec
