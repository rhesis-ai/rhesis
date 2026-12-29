"""The exchange an annotation judged: which ones an annotation on a conversation shows, and
where a trace's reply comes from when the span carries no conversation output."""

import json
from types import SimpleNamespace

from rhesis.backend.app import models
from rhesis.backend.app.services.annotation_exchange import (
    _conversation,
    _span_io,
    _test_exchanges,
    annotated_turn,
)
from rhesis.sdk.spec import MessageSource
from tests.backend.fixtures.outputs import conversation, reply

TWO_EXCHANGES = conversation(
    [("Hi", "Where to?"), ("Rome", "How many days?")], source=MessageSource.SIMULATED
).dumped()


def _annotation(target_type, reference=None):
    return SimpleNamespace(target_type=target_type, target_reference=reference)


class TestAnnotatedTurn:
    def test_turn_target_names_its_turn(self):
        assert annotated_turn(_annotation("turn", "Turn 2"), None) == 2

    def test_metric_target_takes_the_earliest_flagged_turn(self):
        metrics = {"Fidelity": {"relevant_turns": [4, 2, 3]}}
        assert annotated_turn(_annotation("metric", "fidelity"), metrics) == 2

    def test_metric_without_flagged_turns_means_the_whole_conversation(self):
        metrics = {"Fidelity": {"relevant_turns": []}}
        assert annotated_turn(_annotation("metric", "Fidelity"), metrics) is None
        assert annotated_turn(_annotation("metric", "Unknown"), metrics) is None
        assert annotated_turn(_annotation("metric", "Fidelity"), None) is None

    def test_whole_result_target_means_the_whole_conversation(self):
        assert annotated_turn(_annotation("test_result"), None) is None


class TestConversation:
    def test_named_reply_comes_with_the_exchanges_before_it(self):
        assert _conversation(TWO_EXCHANGES, 2, whole=False) == [
            ("Hi", "Where to?"),
            ("Rome", "How many days?"),
        ]

    def test_unnamed_or_missing_reply_falls_back_to_the_first(self):
        assert _conversation(TWO_EXCHANGES, None, whole=False) == [("Hi", "Where to?")]
        assert _conversation(TWO_EXCHANGES, 9, whole=False) == [("Hi", "Where to?")]

    def test_whole_takes_every_exchange_whichever_is_named(self):
        assert len(_conversation(TWO_EXCHANGES, 1, whole=True)) == 2

    def test_a_lone_reply_is_a_conversation_of_one_exchange(self):
        assert _conversation(reply("Sure").dumped(), None, whole=False) == [("Hi", "Sure")]
        assert _conversation(reply("Sure").dumped(), None, whole=True) == [("Hi", "Sure")]

    def test_no_output_has_no_conversation(self):
        assert _conversation(None, 1, whole=True) is None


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


def test_a_test_shows_its_first_sent_message_and_no_old_explorer_output(
    test_db, test_org_id, authenticated_user_id
):
    test = models.Test(
        messages=[
            {"role": "user", "content": "Hi"},
            {"role": "assistant", "content": "Hello"},
            {"role": "user", "content": "Refund?"},
        ],
        test_metadata={"output": "stale explorer output", "label": "fail"},
        organization_id=test_org_id,
        user_id=authenticated_user_id,
    )
    test_db.add(test)
    test_db.flush()

    assert _test_exchanges(test_db, [test.id]) == {test.id: ("Refund?", None)}
