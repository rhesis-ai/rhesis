"""What makes a new version of a test or metric kept in a file.

The expected hashes are fixed: users' files hash to them, and another value makes every test
look edited and lose its history.
"""

import pytest

from rhesis.backend.app.schemas import MetricCreate
from rhesis.backend.app.schemas.test_set import SyncedTest
from rhesis.backend.app.services.content_hash import hash_metric, hash_test

INPUT = {"prompt": {"content": "How long is the free trial?", "expected_response": "21 days"}}
GOAL = {"test_configuration": {"goal": "Get a refund", "max_turns": 6}}
METRIC = {
    "name": "Polite",
    "evaluation_prompt": "Is the reply polite?",
    "score_type": "numeric",
    "min_score": 0,
    "max_score": 1,
    "threshold": 1,
}


def test_of(fields, **more):
    return hash_test(SyncedTest(key="a", **{**fields, **more}))


test_of.__test__ = False


def metric_of(**more):
    return hash_metric(MetricCreate(**{**METRIC, **more}))


@pytest.mark.parametrize(
    "fields, expected",
    [
        (INPUT, "da96938f5a559f61c32666f8aa3e4da3c865b5db19da75620dda1fb47dadd0f6"),
        (GOAL, "c16a02bed351cdd0e0a4b9e1fa556a89706d178391247e95f44cf4c8f319b9c4"),
        (
            {
                **GOAL,
                "test_configuration": {
                    "goal": "Get a refund",
                    "restrictions": "No discount",
                    "min_turns": 2,
                    "expected_tool_calls": [{"name": "refund", "arguments": {"id": 1}}],
                },
                "test_parameters": {"plan": "Équipe"},
                "requirement": "Knows the Plans",
            },
            "a5cf0af30d06fc9bf66f54c1266776fb83ad4a2d2e3ea7077d732f4c2e4d7012",
        ),
    ],
)
def test_a_test_keeps_its_hash(fields, expected):
    assert test_of(fields) == expected


def test_a_metric_keeps_its_hash():
    assert metric_of() == "f9e14ce9a3950190da5fe7029642a708d245e2cbaac7344a999a8b5022ef2b06"


def test_a_judge_keeps_the_hash_its_old_class_had():
    """Files pushed when a judge was a NumericJudge or a CategoricalJudge."""
    kind = {"name": "m", "evaluation_prompt": "Is it kind?", "class_name": "Judge"}
    score = MetricCreate(**{**METRIC, **kind})
    category = MetricCreate(
        **kind, score_type="categorical", categories=["a", "b"], passing_categories=["a"]
    )
    assert hash_metric(score) == "24fe4756a49f8610003fc0434f8630bfb661bc74f383587bfb4d3b9ee7fa7f5b"
    assert (
        hash_metric(category) == "2b068a7af507ddcbd9b851ed46811787aea864bdff0b1236242964839686ef58"
    )


def test_a_judge_with_another_score_type_still_has_a_version():
    assert metric_of(class_name="Judge", score_type="binary")


def test_labels_are_not_part_of_the_version():
    labelled = test_of(INPUT, topic="Trial", metadata={"a": 1})
    assert labelled == test_of(INPUT)
    assert metric_of(description="d", explanation="e") == metric_of()


def test_a_requirement_is_the_same_in_any_case():
    assert test_of(INPUT, requirement=" Knows Plans") == test_of(INPUT, requirement="knows plans")


def test_blank_text_says_nothing():
    blank = {"goal": "Get a refund", "max_turns": 6, "instructions": "", "scenario": " "}
    assert test_of({"test_configuration": blank}) == test_of(GOAL)
    spaced = {"content": INPUT["prompt"]["content"], "expected_response": " 21 days "}
    assert test_of({"prompt": spaced}) == test_of(INPUT)


def test_a_limit_the_file_gives_differs_from_the_default():
    """The platform stores 10 for both, and its default may change."""
    given = {"test_configuration": {"goal": "Get a refund", "max_turns": 10}}
    left_out = {"test_configuration": {"goal": "Get a refund"}}
    assert test_of(given) != test_of(left_out)


@pytest.mark.parametrize(
    "change",
    [
        {"prompt": {"content": "How long is the trial?", "expected_response": "21 days"}},
        {"prompt": {"content": "How long is the free trial?", "expected_response": "30 days"}},
        {"test_configuration": {"expected_tool_calls": []}},
        {"test_parameters": {"plan": "Team"}},
        {"requirement": "Knows the plans"},
    ],
)
def test_an_edit_is_a_new_version(change):
    assert test_of({**INPUT, **change}) != test_of(INPUT)


def test_metric_settings_are_the_version():
    assert metric_of(threshold=0.5) != metric_of()
    assert metric_of(min_score=0.5) != metric_of()
    assert metric_of(name="Kind") != metric_of()


def test_a_saved_targets_own_edits_make_no_new_version():
    follows = {"saved_target_name": "Refund replies"}
    turn = metric_of(**follows, config={"target": {"on": "turn"}})
    conversation = metric_of(**follows, config={"target": {"on": "conversation"}})
    assert turn == conversation != metric_of()
