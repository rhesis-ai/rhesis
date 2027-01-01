"""The exchange an annotation judged: which turn a multi-turn annotation shows, and where a
trace's reply comes from when the span carries no conversation output."""

import json
import uuid
from types import SimpleNamespace

from rhesis.backend.app import models
from rhesis.backend.app.services.annotation_exchange import (
    _span_io,
    _test_result_exchanges,
    annotated_turn,
    conversation_turn,
)

SUMMARY = {
    "conversation_summary": [
        {"turn": 1, "penelope_message": "Hi", "target_response": "Where to?"},
        {"turn": 2, "penelope_message": "Rome", "target_response": "How many days?"},
    ]
}


def _annotation(target_type, reference=None):
    return SimpleNamespace(target_type=target_type, target_reference=reference)


class TestAnnotatedTurn:
    def test_turn_target_names_its_turn(self):
        assert annotated_turn(_annotation("turn", "Turn 2"), None) == 2

    def test_metric_target_takes_the_earliest_flagged_turn(self):
        metrics = {"metrics": {"Fidelity": {"relevant_turns": [4, 2, 3]}}}
        assert annotated_turn(_annotation("metric", "fidelity"), metrics) == 2

    def test_metric_without_flagged_turns_means_the_whole_conversation(self):
        metrics = {"metrics": {"Fidelity": {"relevant_turns": []}}}
        assert annotated_turn(_annotation("metric", "Fidelity"), metrics) is None
        assert annotated_turn(_annotation("metric", "Unknown"), metrics) is None
        assert annotated_turn(_annotation("metric", "Fidelity"), None) is None

    def test_whole_result_target_means_the_whole_conversation(self):
        assert annotated_turn(_annotation("test_result"), None) is None


class TestConversationTurn:
    def test_named_turn(self):
        assert conversation_turn(SUMMARY, 2) == ("Rome", "How many days?")

    def test_unnamed_or_missing_turn_falls_back_to_turn_one(self):
        assert conversation_turn(SUMMARY, None) == ("Hi", "Where to?")
        assert conversation_turn(SUMMARY, 9) == ("Hi", "Where to?")

    def test_single_turn_output_has_no_conversation(self):
        assert conversation_turn({"output": "Sure"}, None) is None
        assert conversation_turn(None, 1) is None


class TestSpanIo:
    def _span(self, **attributes):
        return SimpleNamespace(attributes=attributes)

    def test_conversation_attributes_win(self):
        span = self._span(
            **{
                "rhesis.conversation.input": "Hi",
                "rhesis.conversation.output": "Hello",
                "function.result": json.dumps({"response": "ignored"}),
            }
        )
        assert _span_io(span) == ("Hi", "Hello")

    def test_reply_falls_back_to_the_endpoint_result(self):
        span = self._span(
            **{
                "rhesis.conversation.input": "Hi",
                "function.result": json.dumps({"response": "Where to?", "phase": "greeting"}),
            }
        )
        assert _span_io(span) == ("Hi", "Where to?")

    def test_plain_text_result_is_used_as_is(self):
        span = self._span(**{"function.result": "Where to?"})
        assert _span_io(span) == (None, "Where to?")


def test_a_result_keeps_the_question_it_was_asked(test_db, test_org_id, authenticated_user_id):
    """Editing a test gives it another prompt; its old answers belong to the old question."""
    owner = {"organization_id": test_org_id, "user_id": authenticated_user_id}
    asked = models.Prompt(content="Old question", **owner)
    edited = models.Prompt(content="New question", **owner)
    test_db.add_all([asked, edited])
    test_db.flush()
    test = models.Test(prompt_id=edited.id, **owner)
    test_db.add(test)
    test_db.flush()
    result = models.TestResult(
        test_id=test.id, prompt_id=asked.id, test_output={"output": "Old answer"}, **owner
    )
    test_db.add(result)
    test_db.flush()
    annotation = SimpleNamespace(
        id=uuid.uuid4(),
        entity_type="TestResult",
        entity_id=result.id,
        target_type="test_result",
        target_reference=None,
    )

    exchanges = _test_result_exchanges(test_db, [annotation])

    assert exchanges[annotation.id] == ("Old question", "Old answer")
