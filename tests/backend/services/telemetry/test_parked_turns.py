"""A turn's reply lands on that turn's root span, whichever arrives first.

All turns of a conversation share one trace id. In a test run the SDK flushes a turn's spans
before it returns the reply. Otherwise the reply usually comes first and the spans follow with
the next export, perhaps together with other turns' spans. These tests commit for real, because
the invoker looks for the stored span on a connection of its own.
"""

import asyncio
import copy
import json
import threading
import time
import uuid
import zlib
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

import pytest
from rhesis.telemetry.schemas import OTELSpan, SpanKind, StatusCode

from rhesis.backend.app import models
from rhesis.backend.app.config.settings import get_redis_settings
from rhesis.backend.app.crud.telemetry import INGEST_LOCK_BUCKETS
from rhesis.backend.app.database import get_db_with_tenant_variables
from rhesis.backend.app.services.invokers.sdk_invoker import SdkEndpointInvoker
from rhesis.backend.app.services.telemetry import conversation_linking, ingest
from rhesis.backend.app.services.telemetry.conversation_linking import (
    ConversationLinkingCache,
    ParkedTurn,
)
from rhesis.backend.app.services.telemetry.otlp import conversation_join
from rhesis.backend.app.services.telemetry.otlp.conversation_join import SDK_PRE_STORE_HOOK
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

    def span(
        self,
        question=None,
        *,
        parent=None,
        status=StatusCode.OK,
        seconds=0.0,
        returned=None,
        named=None,
    ) -> OTELSpan:
        """The root span of the next turn, or a child of ``parent``."""
        self._now += timedelta(seconds=1)
        attributes = {_INPUT_KEY: question, _RETURNED_KEY: returned}
        return OTELSpan(
            trace_id=self.trace_id,
            span_id=uuid.uuid4().hex[:16],
            parent_span_id=parent.span_id if parent else None,
            project_id=self.project_id,
            environment="development",
            conversation_id=named,
            span_name="ai.llm.invoke" if parent else "function.chat",
            span_kind=SpanKind.INTERNAL,
            start_time=self._now - timedelta(seconds=seconds),
            end_time=self._now,
            status_code=status,
            attributes={key: value for key, value in attributes.items() if value is not None},
        )

    def ingest(self, *spans: OTELSpan) -> None:
        """Run the worker's ingest task on one exported batch."""
        job = ingest.IngestJob(
            list(spans), self.organization_id, None, self.project_id, [SDK_PRE_STORE_HOOK]
        )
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
        # The response mapping can change what the function returned.
        conversation.ingest(conversation.span(question, returned=f"{reply} Bye."))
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


@pytest.mark.parametrize("earlier", [[], ["Hi!"]], ids=["", "after a lost root span"])
def test_a_reply_parked_while_its_span_is_being_stored(conversation, monkeypatch, earlier):
    # After ingest looked for a reply, and before the invoker can see the span.
    for reply in earlier:
        conversation.ask("Hi", reply)
    store_spans = ingest.store_spans

    def reply_then_store(*args):
        conversation.ask("Hi", "Hello!")
        return store_spans(*args)

    monkeypatch.setattr(ingest, "store_spans", reply_then_store)
    conversation.ingest(conversation.span("Hi", returned="Hello!"))

    assert conversation.replies() == [("Hi", "Hello!")]


@pytest.mark.parametrize("arrival", ["spans first", "reply first", "reply during storage"])
def test_a_turn_that_joins_its_conversations_trace_keeps_its_reply(
    conversation, monkeypatch, arrival
):
    # The root span names no endpoint, as with an SDK before 0.24.0, so the turn joins.
    joined, own = conversation.trace_id, uuid.uuid4().hex
    conversation.ingest(conversation.span("Hi", named="chat-1"))
    conversation.trace_id = own
    root = conversation.span("Bye", named="chat-1")

    if arrival == "spans first":
        conversation.ask("Bye", "See you!", flushed=[root])
    elif arrival == "reply first":
        conversation.ask("Bye", "See you!")
        conversation.ingest(root)
    else:
        store_spans = ingest.store_spans

        def reply_then_store(*args):
            conversation.ask("Bye", "See you!")
            return store_spans(*args)

        monkeypatch.setattr(ingest, "store_spans", reply_then_store)
        conversation.ingest(root)

    assert conversation.replies() == []
    conversation.trace_id = joined
    assert conversation.replies() == [("Hi", None), ("Bye", "See you!")]


def test_two_first_turns_stored_at_once_share_a_trace(conversation, monkeypatch):
    roots = []
    for question in ("Hi", "Bye"):
        conversation.trace_id = uuid.uuid4().hex
        roots.append(conversation.span(question, named="chat-1"))
    store_spans = ingest.store_spans
    other = threading.Thread(target=conversation.ingest, args=[roots[1]])

    def store_while_another_worker_starts(*args):
        monkeypatch.setattr(ingest, "store_spans", store_spans)
        other.start()
        other.join(timeout=0.5)  # It waits for this turn's commit, and then finds its trace.
        return store_spans(*args)

    monkeypatch.setattr(ingest, "store_spans", store_while_another_worker_starts)
    conversation.ingest(roots[0])
    other.join(timeout=30)

    conversation.trace_id = roots[0].trace_id
    assert [question for question, _ in conversation.replies()] == ["Hi", "Bye"]


def test_a_trace_moved_while_a_worker_waits_for_it_does_not_deadlock(conversation, monkeypatch):
    # Locks are taken in bucket order, so the target's comes before the moved trace's.
    target, moved = sorted(
        (uuid.uuid4().hex for _ in range(2)),
        key=lambda trace_id: zlib.crc32(trace_id.encode()) % INGEST_LOCK_BUCKETS,
    )
    parent = conversation.span("Hi")
    conversation.trace_id = target
    in_target = conversation.span(parent=parent)
    conversation.trace_id = moved
    in_moved, late = conversation.span(parent=parent), conversation.span(parent=parent)

    lock_traces = conversation_join.lock_traces_for_ingest
    other = threading.Thread(target=conversation.ingest, args=[in_target, in_moved])

    def lock_as_the_trace_moves(*args):
        monkeypatch.setattr(conversation_join, "lock_traces_for_ingest", lock_traces)
        lock_traces(*args)
        conversation_join._aliases.set(
            conversation.organization_id, conversation.project_id, moved, target
        )
        other.start()
        other.join(timeout=0.5)  # It holds the target's lock and waits for the moved trace's.

    monkeypatch.setattr(conversation_join, "lock_traces_for_ingest", lock_as_the_trace_moves)
    conversation.ingest(late)
    other.join(timeout=30)
    assert not other.is_alive()

    with get_db_with_tenant_variables(
        conversation.organization_id, "", conversation.project_id
    ) as db:
        stored = {span.span_id: span.trace_id for span in db.query(models.Trace)}
    assert stored == {span.span_id: target for span in (in_target, in_moved, late)}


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


def test_a_lost_or_late_root_span_does_not_shift_replies_that_follow_their_spans(conversation):
    late, *roots = [conversation.span("yes", returned=reply) for reply in "1234"]
    conversation.ask("yes", "1")
    for root, reply in zip(roots, "234", strict=True):
        conversation.ask("yes", reply, flushed=[root])
    assert conversation.replies() == [("yes", reply) for reply in "234"]

    conversation.ingest(late)
    assert conversation.replies() == [("yes", reply) for reply in "1234"]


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
        parent_span_id=None,
        status_code=StatusCode.OK,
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


def test_a_root_span_swaps_its_turn_for_the_one_that_its_function_returned(cache, monkeypatch):
    monkeypatch.setattr(conversation_linking, "_cache", cache)
    trace_id = _park(cache, "of a lost span")
    root = _root(trace_id, **{_RETURNED_KEY: "its own"})

    def inject():
        written = conversation_linking.inject_pending_output([root], "org", "project")
        return written, root.attributes[_OUTPUT_KEY]

    assert [inject(), inject()] == [(1, "of a lost span"), (0, "of a lost span")]
    cache.park_turn("org", "project", trace_id, ParkedTurn("yes", "its own", seconds=1))
    assert [inject(), inject()] == [(1, "its own"), (0, "its own")]
    assert _reply(cache, _root(trace_id)) == "of a lost span"


def test_a_root_span_keeps_its_turn_if_another_one_gets_the_better_turn(monkeypatch):
    cache = _cache()
    trace_id = _park(cache, "of a lost span")
    first, second = (_root(trace_id, **{_RETURNED_KEY: "OK"}) for _ in range(2))
    assert _reply(cache, first) == "of a lost span"
    cache.park_turn("org", "project", trace_id, ParkedTurn("yes", "OK", seconds=1))
    # Both callers read the parked turns before either of them has the new one.
    turns = cache._load_turns({("org", "project", trace_id)})
    with monkeypatch.context() as patched:
        patched.setattr(cache, "_load_turns", lambda keys: copy.deepcopy(turns))
        assert [_reply(cache, root) for root in (second, first)] == ["OK", "of a lost span"]

    assert _reply(cache, _root(trace_id)) is None
    cache.close()


def test_a_root_span_keeps_an_output_that_was_not_parked(cache, monkeypatch):
    monkeypatch.setattr(conversation_linking, "_cache", cache)
    trace_id = _park(cache, "parked")
    root = _root(trace_id, **{_OUTPUT_KEY: "its own", _RETURNED_KEY: "something else"})

    assert conversation_linking.inject_pending_output([root], "org", "project") == 0
    assert _reply(cache, _root(trace_id)) == "parked"


@pytest.mark.parametrize(
    "parked, attributes, may_be_stored",
    [
        ([], {}, True),
        (["lost"], {_RETURNED_KEY: "next"}, True),
        (["next"], {_RETURNED_KEY: "next"}, False),
        (["Changed by the response mapping"], {_RETURNED_KEY: "changed"}, False),
        ([], {_OUTPUT_KEY: "not parked", _RETURNED_KEY: "something else"}, False),
    ],
    ids=["no reply", "a lost turn's reply", "its own", "its own, changed", "not parked"],
)
def test_a_root_span_leaves_a_note_if_the_next_reply_may_be_its_own(
    parked, attributes, may_be_stored
):
    cache = _cache()
    trace_id = _park(cache, *parked)
    cache.turns_of("org", "project", [_root(trace_id, **attributes)])

    turn = ParkedTurn("yes", "next", seconds=1)
    assert cache.park_turn("org", "project", trace_id, turn) is may_be_stored
    cache.close()


def test_a_turn_expires_even_if_its_conversation_goes_on(cache):
    old = time.time() - conversation_linking._CACHE_TTL - 1
    trace_id = _park(cache, "its span was lost", parked_at=old)
    cache.park_turn("org", "project", trace_id, ParkedTurn("yes", "current", seconds=1))

    assert _reply(cache, _root(trace_id)) == "current"
