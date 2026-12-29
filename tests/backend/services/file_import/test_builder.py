"""Tests for file_import.builder: rows read by the SDK's record reader."""

import json
from uuid import UUID

from rhesis.backend.app.services.file_import.builder import (
    messages_with_files,
    read_row,
    rows_to_test_data,
)
from rhesis.backend.app.services.file_import.transforms import normalize_row

FILE = "00000000-0000-4000-8000-0000000000f1"
MESSAGES = [
    {"role": "user", "content": "Hi, I ordered a lamp."},
    {"role": "assistant", "content": "How can I help?"},
    {"role": "user", "content": "It arrived broken."},
]
REPLIES = [{}, {"response": "A full refund."}]
#: The same test as files exported before tests were messages hold it.
OLD_TURNS = [
    {"input": "Hi, I ordered a lamp.", "reply": "How can I help?"},
    {"input": "It arrived broken.", "expect": {"response": "A full refund."}},
]


def built(**row):
    (test,) = rows_to_test_data([normalize_row({"topic": "Refunds", **row})])
    return test


class TestRowsToTestData:
    def test_a_question_keeps_its_expected_answer_and_language(self):
        test = built(input="Hi", expected_response="Hello", language_code="de")
        assert test["messages"] == [{"role": "user", "content": "Hi"}]
        assert test["expect"] == {"replies": [{"response": "Hello"}]}
        assert test["language_code"] == "de"
        assert test["origin"] == "import"

    def test_requirement_is_optional(self):
        test = built(input="Hi")
        assert "requirement" not in test

    def test_a_messages_column_builds_the_messages(self):
        test = built(messages=json.dumps(MESSAGES), expected_replies=json.dumps(REPLIES))
        assert test["messages"] == MESSAGES
        assert test["expect"] == {"replies": REPLIES}
        assert "simulation" not in test

    def test_an_old_turns_column_reads_as_messages(self):
        test = built(turns=json.dumps(OLD_TURNS))
        assert test["messages"] == MESSAGES
        assert test["expect"] == {"replies": REPLIES}
        assert "simulation" not in test

    def test_a_goal_next_to_an_input_is_dropped_and_doesnt_simulate(self):
        test = built(input="My lamp broke", goal="Refunded")
        assert test["messages"] == [{"role": "user", "content": "My lamp broke"}]
        assert "expect" not in test
        assert "simulation" not in test

    def test_a_goal_alone_simulates(self):
        test = built(goal="Refunded")
        assert test["simulation"] == {"goal": "Refunded"}
        assert "messages" not in test

    def test_simulate_continues_after_the_written_messages(self):
        test = built(messages=json.dumps(MESSAGES), goal="Refunded", simulate="true")
        assert test["messages"] == MESSAGES
        assert test["simulation"] == {"goal": "Refunded"}

    def test_a_simulation_field_next_to_an_input_simulates_after_it(self):
        test = built(input="My lamp broke", goal="Refunded", max_turns="2-5")
        assert test["messages"] == [{"role": "user", "content": "My lamp broke"}]
        assert test["simulation"] == {
            "goal": "Refunded",
            "min_messages": 2,
            "max_messages": 5,
        }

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
            "messages": [{"role": "user", "content": "Hi"}],
            "simulation": {
                "goal": "Refunded",
                "instructions": "Ask for a refund",
                "max_messages": 4,
            },
            "metadata": {"owner": "qa"},
        }
        test = built(**record)
        assert {key: test[key] for key in record} == record

    def test_an_old_test_configuration_text_cell_imports(self):
        test = built(
            test_type="Multi-Turn",
            test_configuration=json.dumps({"goal": "Refunded", "max_turns": 4}),
        )
        assert test["simulation"] == {"goal": "Refunded", "max_messages": 4}

    def test_message_files_are_left_out(self):
        messages = [{"role": "user", "content": "Here is my receipt", "files": [FILE]}]
        test = built(messages=json.dumps(messages))
        assert test["messages"] == [{"role": "user", "content": "Here is my receipt"}]

    def test_rows_without_a_test_are_skipped(self):
        rows = [{"topic": "", "requirement": ""}, {"topic": "T", "input": "Hi"}]
        assert [t["topic"] for t in rows_to_test_data(rows)] == ["T"]


class TestReadRow:
    def test_the_first_problem_is_named_where_it_is(self):
        _, problem = read_row({"topic": "T", "messages": [MESSAGES[0], {"role": "user"}]})
        assert problem == "Message 2: content: Field required"

    def test_an_input_next_to_messages_is_refused(self):
        _, problem = read_row(
            {"topic": "T", "input": "Hi", "messages": [{"role": "user", "content": "Hello"}]}
        )
        assert problem == "Pass input or messages, not both"

    def test_a_cell_that_isnt_json_is_named(self):
        _, problem = read_row({"topic": "T", "messages": "[not json"})
        assert problem.startswith("messages isn't valid JSON")

    def test_history_that_expects_something_is_refused(self):
        row = {"topic": "T", "messages": MESSAGES, "expected_replies": [{"response": "Hello"}]}
        _, problem = read_row(row)
        assert "user message 0 is history" in problem

    def test_message_files_are_found_by_position(self):
        messages = [
            {"role": "user", "content": "Hi"},
            {"role": "user", "content": "Here", "files": [FILE]},
        ]
        test, _ = read_row({"topic": "T", "messages": messages})
        assert messages_with_files(test) == [2]
        assert test.messages[1].files == [UUID(FILE)]
