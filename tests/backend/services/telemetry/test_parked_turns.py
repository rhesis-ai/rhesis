"""A turn's reply lands on that turn's root span, whichever arrives first.

All turns of a conversation share one trace id. In a test run the SDK flushes a turn's spans
before it returns the reply. Otherwise the reply usually comes first and the spans follow with
the next export, perhaps together with other turns' spans. These tests commit for real, because
the invoker looks for the stored span on a connection of its own.
"""

import asyncio
import copy
import json
import time
import uuid
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from rhesis.telemetry.schemas import OTELSpan, SpanKind, StatusCode

from rhesis.backend.app import models
from rhesis.backend.app.config.settings import get_redis_settings
from rhesis.backend.app.database import get_db_with_tenant_variables
from rhesis.backend.app.services.invokers.sdk_invoker import SdkEndpointInvoker
from rhesis.backend.app.services.telemetry import conversation_linking, ingest
from rhesis.backend.app.services.telemetry.conversation_linking import (
    ConversationLinkingCache,
    ParkedTurn,
)
from rhesis.backend.jobs.telemetry import ingest as ingest_job
from tests.backend.fixtures.database import AdminSessionLocal

pytestmark = pytest.mark.integration

_INPUT_KEY = "rhesis.conversation.input"
_OUTPUT_KEY = "rhesis.conversation.output"
_RETURNED_KEY = "function.result_preview"


class Conversation:
    """One conversation with an SDK endpoint, in a committed project."""

    def __init__(self, organization_id: str, project_id: str) -> None:
        self.organization_id = organization_id
        self.project_id = project_id
        self.trace_id = uuid.uuid4().hex
        self._now = datetime.now(timezone.utc)

    def span(self, question=None, *, parent=None, status=StatusCode.OK, seconds=0.0) -> OTELSpan:
        """The root span of the next turn, or a child of ``parent``."""
        self._now += timedelta(seconds=1)
        return OTELSpan(
            trace_id=self.trace_id,
            span_id=uuid.uuid4().hex[:16],
            parent_span_id=parent.span_id if parent else None,
            project_id=self.project_id,
            environment="development",
            span_name="ai.llm.invoke" if parent else "function.chat",
            span_kind=SpanKind.INTERNAL,
            start_time=self._now - timedelta(seconds=seconds),
            end_time=self._now,
            status_code=status,
            attributes={} if question is None else {_INPUT_KEY: question},
        )

    def ingest(self, *spans: OTELSpan) -> None:
        """Run the worker's ingest task on one exported batch."""
        job = ingest.IngestJob(list(spans), self.organization_id, None, self.project_id)
        ingest_job.ingest_spans(job.to_message())

    def ask(self, question: str, reply: str, *, flushed=()) -> None:
        """Invoke the endpoint. The SDK exports ``flushed`` before it returns the reply."""

        async def run_function(*args, **kwargs):
            if flushed:
                self.ingest(*flushed)
            return {"status": "success", "output": reply, "trace_id": self.trace_id}

        endpoint = SimpleNamespace(
            id=uuid.uuid4(),
            organization_id=self.organization_id,
            project_id=self.project_id,
            environment="development",
            endpoint_metadata={"sdk_connection": {"function_name": "chat"}},
            request_mapping={"question": "{{ input }}"},
            response_mapping={"output": "{{ output }}"},
            disable_tracing=False,
        )
        invoker = SdkEndpointInvoker()
        with (
            patch.object(invoker, "_determine_invocation_context", return_value=(True, "RPC")),
            patch.object(invoker, "_execute_via_rpc", AsyncMock(side_effect=run_function)),
        ):
            result = asyncio.run(invoker.invoke(None, endpoint, {"input": question}))
        assert result["output"] == reply

    def replies(self) -> list:
        """(question, stored reply) of every root span, in turn order."""
        with get_db_with_tenant_variables(self.organization_id, "", self.project_id) as db:
            roots = (
                db.query(models.Trace)
                .filter(models.Trace.trace_id == self.trace_id)
                .filter(models.Trace.parent_span_id.is_(None))
                .order_by(models.Trace.start_time)
                .all()
            )
        return [(root.attributes[_INPUT_KEY], root.attributes.get(_OUTPUT_KEY)) for root in roots]


def _cache(in_redis: bool = True) -> ConversationLinkingCache:
    cache = ConversationLinkingCache()
    if in_redis:
        get_redis_settings.cache_clear()
        cache.initialize()
        assert cache._using_redis, "test Redis is not reachable"
    return cache


@pytest.fixture
def conversation(real_commit_test_db, monkeypatch):
    cache = _cache()
    monkeypatch.setattr(conversation_linking, "_cache", cache)
    with AdminSessionLocal() as admin:
        org = models.Organization(name=f"parked-turns-{uuid.uuid4().hex[:8]}")
        admin.add(org)
        admin.flush()
        project = models.Project(name="Parked turns", organization_id=org.id)
        admin.add(project)
        admin.commit()
        organization_id, project_id = str(org.id), str(project.id)
    real_commit_test_db.info["_owned_org_ids"].append(organization_id)
    yield Conversation(organization_id, project_id)
    cache.close()


@pytest.mark.parametrize("arrival", ["spans first", "reply first", "one batch, last turn first"])
def test_every_turn_keeps_its_own_reply(conversation, arrival):
    turns = [("Hi", "Hello!"), ("yes", "after the first yes"), ("yes", "after the second yes")]
    roots = []
    for question, reply in turns:
        root = conversation.span(question)
        conversation.ask(question, reply, flushed=[root] if arrival == "spans first" else [])
        if arrival == "reply first":
            conversation.ingest(root)
        roots.append(root)
    if arrival == "one batch, last turn first":
        conversation.ingest(*reversed(roots))

    assert conversation.replies() == turns


def test_a_turn_with_an_empty_reply_does_not_get_the_next_one(conversation):
    conversation.ask("Hi", "")
    conversation.ask("Hi", "Hello!")
    conversation.ingest(conversation.span("Hi"), conversation.span("Hi"))

    assert conversation.replies() == [("Hi", None), ("Hi", "Hello!")]


@pytest.mark.parametrize("start", ["", "You are a customer. " * 10], ids=["short", "same start"])
def test_a_reply_whose_span_is_lost_does_not_go_to_the_next_question(conversation, start):
    question = f"{start}Say bye."
    conversation.ask(f"{start}Say hi.", "Hello!")
    conversation.ask(question, "See you!", flushed=[conversation.span(question)])

    assert conversation.replies() == [(question, "See you!")]


def test_an_unanswered_question_does_not_get_the_reply_to_a_longer_one(conversation):
    unanswered, answered = conversation.span("Hi"), conversation.span("Hi there")
    conversation.ask("Hi there", "Hello!", flushed=[unanswered, answered])

    assert conversation.replies() == [("Hi", None), ("Hi there", "Hello!")]


@pytest.mark.parametrize("question", ["Hi\x00", "Hi " * 100], ids=["NUL", "cut"])
def test_a_question_that_is_not_stored_as_it_was_asked(conversation, question):
    # Postgres takes no NUL characters, and a span limit can cut a long question.
    conversation.ask(question, "Hello!", flushed=[conversation.span(question[:128])])

    assert [reply for _, reply in conversation.replies()] == ["Hello!"]


def test_a_batch_without_the_root_span_leaves_the_reply_parked(conversation):
    root = conversation.span("Hi")
    conversation.ask("Hi", "Hello!")
    conversation.ingest(conversation.span(parent=root))
    conversation.ingest(root)

    assert conversation.replies() == [("Hi", "Hello!")]


def test_a_reply_that_comes_before_its_span_takes_no_connection(conversation, monkeypatch):
    # The invoker's caller may hold one already, so a second one could use up the pool.
    connect = Mock(side_effect=conversation_linking.get_db_with_tenant_variables)
    monkeypatch.setattr(conversation_linking, "get_db_with_tenant_variables", connect)
    for question, reply in [("Hi", "Hello!"), ("Any news?", ""), ("And now?", "Yes.")]:
        conversation.ask(question, reply)
        conversation.ingest(conversation.span(question))
    connect.assert_not_called()

    conversation.ask("Bye", "See you!", flushed=[conversation.span("Bye")])
    connect.assert_called_once()


def test_a_reply_that_comes_after_its_span_without_redis(conversation, monkeypatch):
    # Then ingest, which runs in another process, can't tell the invoker about the span.
    monkeypatch.setattr(conversation_linking, "_cache", _cache(in_redis=False))
    conversation.ask("Hi", "Hello!", flushed=[conversation.span("Hi")])

    assert conversation.replies() == [("Hi", "Hello!")]


def test_a_reply_finds_its_span_even_if_ingest_does_not_look_again(conversation, monkeypatch):
    # The worker can be stopped right after it stored the span.
    monkeypatch.setattr(ingest_job, "process_stored_spans", Mock(side_effect=SystemError))
    conversation.ask("Hi", "Hello!", flushed=[conversation.span("Hi")])

    assert conversation.replies() == [("Hi", "Hello!")]


def test_a_reply_parked_while_its_span_is_being_stored(conversation, monkeypatch):
    # After ingest looked for a reply, and before the invoker can see the span.
    store_spans = ingest.store_spans

    def reply_then_store(*args):
        conversation.ask("Hi", "Hello!")
        return store_spans(*args)

    monkeypatch.setattr(ingest, "store_spans", reply_then_store)
    conversation.ingest(conversation.span("Hi"))

    assert conversation.replies() == [("Hi", "Hello!")]


def test_a_span_that_comes_again_does_not_get_the_next_reply(conversation):
    # A resent batch. Ingest's second look at a span is the same case.
    turns = [("yes", "after the first yes"), ("yes", "after the second yes")]
    first, second = conversation.span("yes"), conversation.span("yes")
    conversation.ask(*turns[0])
    conversation.ingest(first)
    conversation.ask(*turns[1])
    conversation.ingest(first)
    conversation.ingest(second)

    assert conversation.replies() == turns


def test_a_failed_attempt_to_store_a_span_keeps_its_reply(conversation, monkeypatch):
    conversation.ask("Hi", "Hello!")
    root = conversation.span("Hi")
    with monkeypatch.context() as patched, pytest.raises(ingest.SpanStorageError):
        patched.setattr(ingest, "store_spans", Mock(side_effect=ConnectionError))
        conversation.ingest(root)
    conversation.ingest(root)

    assert conversation.replies() == [("Hi", "Hello!")]


def test_a_reply_is_returned_even_if_linking_it_fails(conversation, monkeypatch):
    unreachable = Mock(side_effect=ConnectionError)
    monkeypatch.setattr(conversation_linking, "recent_root_spans", unreachable)
    conversation.ask("Hi", "Hello!", flushed=[conversation.span("Hi")])

    unreachable.assert_called_once()
    assert conversation.replies() == [("Hi", None)]


def test_an_unanswered_turn_does_not_get_the_reply_to_its_retry(conversation):
    # The call failed on our side only, so its span is stored and no reply is parked.
    conversation.ingest(conversation.span("Hi"))
    conversation.ask("Hi", "Hello!", flushed=[conversation.span("Hi")])

    assert conversation.replies() == [("Hi", None), ("Hi", "Hello!")]


def test_a_failed_turn_does_not_get_the_reply_to_its_retry(conversation):
    # The SDK only flushes after a success, so both root spans come in one batch.
    failed, retried = conversation.span("Hi", status=StatusCode.ERROR), conversation.span("Hi")
    conversation.ask("Hi", "Hello!", flushed=[failed, retried])

    assert conversation.replies() == [("Hi", None), ("Hi", "Hello!")]


@pytest.mark.parametrize("spans_first", [True, False])
def test_a_timed_out_turn_does_not_get_the_reply_to_its_retry(conversation, spans_first):
    # The function runs on after the platform stops waiting, and ends during the second call.
    roots = [conversation.span("Hi", seconds=130), conversation.span("Hi")]
    conversation.ask("Hi", "Hello!", flushed=roots if spans_first else [])
    if not spans_first:
        conversation.ingest(*roots)

    assert conversation.replies() == [("Hi", None), ("Hi", "Hello!")]


# ---------------------------------------------------------------------------
# The cache by itself
# ---------------------------------------------------------------------------


@pytest.fixture(params=["in Redis", "in memory"])
def cache(request):
    cache = _cache(in_redis=request.param == "in Redis")
    yield cache
    cache.close()


def _park(cache, *replies, **fields) -> str:
    """Park replies to the same question in one new conversation. Returns its trace id."""
    trace_id = uuid.uuid4().hex
    for reply in replies:
        cache.park_turn("org", "project", trace_id, ParkedTurn("yes", reply, seconds=1, **fields))
    return trace_id


def _root(trace_id: str, **attributes) -> SimpleNamespace:
    now = datetime.now(timezone.utc)
    return SimpleNamespace(
        trace_id=trace_id,
        span_id=uuid.uuid4().hex[:16],
        attributes={_INPUT_KEY: "yes", **attributes},
        start_time=now,
        end_time=now,
    )


def _reply(cache, root):
    [turn] = cache.turns_of("org", "project", [root])
    return turn and turn.output


def test_a_root_span_keeps_its_turn(cache):
    trace_id = _park(cache, "first", "second")
    first, second, third = _root(trace_id), _root(trace_id), _root(trace_id)

    replies = [_reply(cache, root) for root in (first, second, first, third)]
    assert replies == ["first", "second", "first", None]


def test_two_root_spans_never_share_a_turn(monkeypatch):
    # Both callers read the parked turns before either of them has one.
    cache = _cache()
    trace_id = _park(cache, "first", "second")
    turns = cache._load_turns({("org", "project", trace_id)})
    monkeypatch.setattr(cache, "_load_turns", lambda keys: copy.deepcopy(turns))

    assert [_reply(cache, _root(trace_id)) for _ in range(2)] == ["first", "second"]
    cache.close()


@pytest.mark.parametrize(
    "recorded", [str, lambda reply: json.dumps({"output": reply})], ids=["text", "dict"]
)
def test_a_lost_or_late_root_span_does_not_shift_the_next_replies(cache, recorded):
    late, *others = "1", "10", 'Sure, "café":\n- one', "Long. " * 500
    trace_id = _park(cache, late, *others)
    roots = [
        _root(trace_id, **{_RETURNED_KEY: recorded(reply)[:1000]}) for reply in (*others, late)
    ]

    assert [_reply(cache, root) for root in roots] == [*others, late]


def test_turns_go_in_order_if_no_reply_is_in_the_result(cache):
    # The response mapping changed the text, and an empty reply never counts as returned.
    trace_id = _park(cache, "First!", "")
    roots = [
        _root(trace_id, **{_RETURNED_KEY: json.dumps({"output": text, "note": ""})})
        for text in ("first", "second")
    ]

    assert [_reply(cache, root) for root in roots] == ["First!", ""]


def test_a_turn_expires_even_if_its_conversation_goes_on(cache):
    old = time.time() - conversation_linking._CACHE_TTL - 1
    trace_id = _park(cache, "its span was lost", parked_at=old)
    cache.park_turn("org", "project", trace_id, ParkedTurn("yes", "current", seconds=1))

    assert _reply(cache, _root(trace_id)) == "current"
