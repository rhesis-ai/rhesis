"""Tests for file_import.builder: rows read by the SDK's record reader."""

import json
from uuid import UUID

from rhesis.backend.app.services.file_import.builder import (
    read_row,
    rows_to_test_data,
    turns_with_files,
)
from rhesis.backend.app.services.file_import.transforms import normalize_row

FILE = "00000000-0000-4000-8000-0000000000f1"
TURNS = [
    {"input": "Hi, I ordered a lamp.", "reply": "How can I help?"},
    {"input": "It arrived broken.", "expect": {"response": "A full refund."}},
]


def built(**row):
    (test,) = rows_to_test_data([normalize_row({"topic": "Refunds", **row})])
    return test


class TestRowsToTestData:
    def test_a_question_keeps_its_expected_answer_and_language(self):
        test = built(input="Hi", expected_response="Hello", language_code="de")
        assert test["turns"] == [{"input": "Hi", "expect": {"response": "Hello"}}]
        assert test["language_code"] == "de"
        assert test["origin"] == "import"

    def test_requirement_is_optional(self):
        test = built(input="Hi")
        assert "requirement" not in test

    def test_a_turns_column_builds_the_turns(self):
        test = built(turns=json.dumps(TURNS))
        assert test["turns"] == TURNS
        assert "simulation" not in test

    def test_a_goal_next_to_an_input_keeps_the_turn_and_doesnt_simulate(self):
        test = built(input="My lamp broke", goal="Refunded")
        assert test["turns"] == [{"input": "My lamp broke"}]
        assert test["expect"] == {"goal": "Refunded"}
        assert "simulation" not in test

    def test_a_goal_alone_simulates(self):
        test = built(goal="Refunded")
        assert test["simulation"] == {}
        assert "turns" not in test

    def test_simulate_continues_after_the_written_turns(self):
        test = built(turns=json.dumps(TURNS), goal="Refunded", simulate="true")
        assert len(test["turns"]) == 2
        assert test["simulation"] == {}

    def test_a_simulation_field_next_to_an_input_simulates_after_it(self):
        test = built(input="My lamp broke", goal="Refunded", max_turns="2-5")
        assert test["turns"] == [{"input": "My lamp broke"}]
        assert test["simulation"] == {"min_turns": 2, "max_turns": 5}

    def test_a_category_column_is_the_topic_paths_first_level(self):
        test = built(input="Hi", category="Billing")
        assert test["topic"] == "Billing › Refunds"

    def test_metrics_and_expected_tool_calls_import(self):
        metric = {"name": "Polite", "class_name": "NumericJudge", "evaluation_prompt": "Polite?"}
        test = built(
            input="Book it",
            expected_tool_calls=json.dumps([{"name": "book_flight"}]),
            metrics=json.dumps([metric]),
        )
        assert test["expect"] == {"tool_calls": [{"name": "book_flight"}]}
        assert [m["name"] for m in test["metrics"]] == ["Polite"]

    def test_a_json_record_imports_as_written(self):
        record = {
            "turns": [{"input": "Hi"}],
            "simulation": {"instructions": "Ask for a refund", "max_turns": 4},
            "expect": {"goal": "Refunded"},
            "metadata": {"owner": "qa"},
        }
        test = built(**record)
        assert {key: test[key] for key in record} == record

    def test_an_old_test_configuration_text_cell_imports(self):
        test = built(
            test_type="Multi-Turn",
            test_configuration=json.dumps({"goal": "Refunded", "max_turns": 4}),
        )
        assert test["simulation"] == {"max_turns": 4}
        assert test["expect"] == {"goal": "Refunded"}

    def test_turn_files_are_left_out(self):
        turns = [{"input": "Here is my receipt", "files": [FILE]}]
        test = built(turns=json.dumps(turns))
        assert test["turns"] == [{"input": "Here is my receipt"}]

    def test_rows_without_a_test_are_skipped(self):
        rows = [{"topic": "", "requirement": ""}, {"topic": "T", "input": "Hi"}]
        assert [t["topic"] for t in rows_to_test_data(rows)] == ["T"]


class TestReadRow:
    def test_the_first_problem_is_named_where_it_is(self):
        _, problem = read_row({"topic": "T", "turns": [{"input": "Hi"}, {"reply": "x"}]})
        assert problem == "Turn 2: input: Field required"

    def test_an_input_next_to_turns_is_refused(self):
        _, problem = read_row({"topic": "T", "input": "Hi", "turns": [{"input": "Hello"}]})
        assert problem == "Pass input or turns, not both"

    def test_a_cell_that_isnt_json_is_named(self):
        _, problem = read_row({"topic": "T", "turns": "[not json"})
        assert problem.startswith("turns isn't valid JSON")

    def test_a_given_turn_that_expects_something_is_refused(self):
        turns = [{"input": "Hi", "reply": "Hello", "expect": {"response": "Hello"}}]
        _, problem = read_row({"topic": "T", "turns": turns})
        assert "given history" in problem

    def test_turn_files_are_found_by_place(self):
        turns = [{"input": "Hi"}, {"input": "Here", "files": [FILE]}]
        test, _ = read_row({"topic": "T", "turns": turns})
        assert turns_with_files(test) == [2]
        assert test.turns[1].files == [UUID(FILE)]
