"""Metrics a run's plan leaves out because they can judge none of its tests."""

import uuid
from types import SimpleNamespace

import pytest

from rhesis.backend.jobs.execution.metric_plan import _left_out


def _metric(name, target=None, ground_truth=False):
    return SimpleNamespace(
        id=uuid.uuid4(),
        name=name,
        class_name="NumericJudge",
        backend="rhesis",
        target={"on": target} if target else None,
        requires_ground_truth=ground_truth,
    )


@pytest.mark.unit
class TestLeftOut:
    def test_a_conversation_metric_on_single_turn_tests_is_left_out_with_why(self):
        conversation = _metric("Conversation resolved", target="conversation")
        turn = _metric("Helpfulness", target="turn")

        left_out = _left_out([([conversation, turn], [False, False])])

        assert [entry["name"] for entry in left_out] == ["Conversation resolved"]
        assert "single-turn" in left_out[0]["reason"]
        assert left_out[0]["id"] == str(conversation.id)

    def test_a_metric_one_test_can_take_is_not_left_out(self):
        conversation = _metric("Conversation resolved", target="conversation")

        assert _left_out([([conversation], [False, True])]) == []

    def test_a_metric_another_group_judges_is_not_left_out(self):
        conversation = _metric("Conversation resolved", target="conversation")

        groups = [([conversation], [False]), ([conversation], [True])]

        assert _left_out(groups) == []


@pytest.mark.unit
def test_a_metric_no_test_of_either_kind_takes_gives_both_reasons():
    metric = _metric("Exact answer", target="conversation", ground_truth=True)
    metric.ground_truth_required = True

    [entry] = _left_out([([metric], [False, True, False])])

    assert "single-turn" in entry["reason"] and "expected response" in entry["reason"]
