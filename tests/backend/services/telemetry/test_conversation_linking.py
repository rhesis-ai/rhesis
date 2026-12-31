"""Tests for conversation_linking deferred caches.

Covers both caches:
1. Conversation ID linking (first-turn patching)
2. Mapped output injection (per-turn, before span storage)

Also tests TTL eviction of stale entries and the ConversationLinkingCache
class (Redis mode with mocks, in-memory mode, fallback behaviour).
"""

import json
import time
import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest

from rhesis.backend.app.config.settings import get_redis_settings
from rhesis.backend.app.services.telemetry.conversation_linking import (
    _CACHE_TTL,
    ConversationLinkingCache,
    ParkedTurn,
    PendingConversationLink,
    _cache,
    _evict_stale,
    apply_pending_conversation_links,
    apply_pending_files,
    get_trace_id_from_pending_links,
    inject_pending_output,
    register_pending_conversation_link,
    register_pending_files,
    register_pending_output,
)

ORG = "org-1"
PROJ = "proj-1"


def _k(trace_id: str) -> tuple:
    return (ORG, PROJ, trace_id)


def _outputs(trace_id: str) -> list:
    """The outputs parked in memory for a trace."""
    return [turn.output for key, turn in _cache._parked_turns if key == _k(trace_id)]


@pytest.fixture(autouse=True)
def clear_caches(monkeypatch):
    """Ensure both in-memory caches are empty before and after each test."""
    get_redis_settings.cache_clear()
    _cache._pending_links.clear()
    _cache._parked_turns.clear()
    # Ensure module-level cache uses in-memory mode for unit tests
    orig_redis = _cache._redis
    _cache._redis = None
    # An app lifespan may have connected it; no reconnect mid-test.
    monkeypatch.setattr(_cache, "_retry_at", float("inf"))
    yield
    _cache._pending_links.clear()
    _cache._parked_turns.clear()
    _cache._redis = orig_redis
    get_redis_settings.cache_clear()


# ---------------------------------------------------------------
# 1. Conversation ID linking
# ---------------------------------------------------------------


@pytest.mark.unit
class TestRegisterPendingConversationLink:
    """Tests for register_pending_conversation_link()."""

    def test_parks_link_in_cache(self):
        register_pending_conversation_link(
            trace_id="trace-1",
            conversation_id="conv-1",
            organization_id=ORG,
            project_id=PROJ,
        )

        entry = _cache._pending_links[_k("trace-1")]
        assert entry.conversation_id == "conv-1"

    def test_overwrites_existing_entry(self):
        register_pending_conversation_link("trace-1", "conv-old", ORG, PROJ)
        register_pending_conversation_link("trace-1", "conv-new", ORG, PROJ)

        assert _cache._pending_links[_k("trace-1")].conversation_id == "conv-new"

    def test_multiple_traces(self):
        register_pending_conversation_link("trace-1", "conv-1", ORG, PROJ)
        register_pending_conversation_link("trace-2", "conv-2", ORG, PROJ)

        assert len(_cache._pending_links) == 2


@pytest.mark.unit
class TestApplyPendingConversationLinks:
    """Tests for apply_pending_conversation_links()."""

    def test_applies_matching_link(self):
        register_pending_conversation_link("trace-1", "conv-1", ORG, PROJ)

        mock_span = Mock(parent_span_id=None, source_trace_id=None)
        mock_span.trace_id = "trace-1"
        mock_span.project_id = "proj-1"
        mock_span.organization_id = ORG

        mock_db = Mock()
        with (
            patch(
                "rhesis.backend.app.services.telemetry.conversation_linking"
                ".update_conversation_id_for_trace",
                return_value=1,
            ) as mock_update,
            patch(
                "rhesis.backend.app.database.bind_scope_to_session",
            ) as mock_bind_scope,
        ):
            total = apply_pending_conversation_links(mock_db, [mock_span])

        assert total == 1
        mock_update.assert_called_once_with(mock_db, "trace-1", "conv-1", "org-1")
        # The caller already bound the session; the cache never rebinds it.
        mock_bind_scope.assert_not_called()

    def test_removes_entry_after_application(self):
        register_pending_conversation_link("trace-1", "conv-1", ORG, PROJ)

        mock_span = Mock(parent_span_id=None, source_trace_id=None)
        mock_span.trace_id = "trace-1"
        mock_span.project_id = "proj-1"
        mock_span.organization_id = ORG
        mock_db = Mock()

        with (
            patch(
                "rhesis.backend.app.services.telemetry.conversation_linking"
                ".update_conversation_id_for_trace",
                return_value=1,
            ),
            patch(
                "rhesis.backend.app.database.bind_scope_to_session",
            ),
        ):
            apply_pending_conversation_links(mock_db, [mock_span])

        assert _k("trace-1") not in _cache._pending_links

    def test_no_match_returns_zero(self):
        register_pending_conversation_link("trace-other", "conv-1", ORG, PROJ)

        mock_span = Mock()
        mock_span.trace_id = "trace-unrelated"
        mock_db = Mock()

        total = apply_pending_conversation_links(mock_db, [mock_span])

        assert total == 0
        # The unmatched entry should still be in the cache
        assert _k("trace-other") in _cache._pending_links

    def test_empty_spans_returns_zero(self):
        register_pending_conversation_link("trace-1", "conv-1", ORG, PROJ)

        mock_db = Mock()
        total = apply_pending_conversation_links(mock_db, [])

        assert total == 0

    def test_deduplicates_trace_ids(self):
        """Multiple spans with the same trace_id should only trigger one UPDATE."""
        register_pending_conversation_link("trace-1", "conv-1", ORG, PROJ)

        span_a = Mock(parent_span_id=None, source_trace_id=None)
        span_a.trace_id = "trace-1"
        span_a.project_id = "proj-1"
        span_a.organization_id = ORG
        span_b = Mock(parent_span_id=None, source_trace_id=None)
        span_b.trace_id = "trace-1"
        span_b.project_id = "proj-1"
        span_b.organization_id = ORG

        mock_db = Mock()
        with (
            patch(
                "rhesis.backend.app.services.telemetry.conversation_linking"
                ".update_conversation_id_for_trace",
                return_value=2,
            ) as mock_update,
            patch(
                "rhesis.backend.app.database.bind_scope_to_session",
            ),
        ):
            total = apply_pending_conversation_links(mock_db, [span_a, span_b])

        assert total == 2
        mock_update.assert_called_once()


@pytest.mark.unit
class TestGetTraceIdFromPendingLinks:
    """Tests for get_trace_id_from_pending_links()."""

    def test_returns_trace_id_when_found(self):
        register_pending_conversation_link("trace-1", "conv-1", ORG, PROJ)

        result = get_trace_id_from_pending_links("conv-1", ORG, PROJ)

        assert result == "trace-1"

    def test_returns_none_when_not_found(self):
        register_pending_conversation_link("trace-1", "conv-1", ORG, PROJ)

        result = get_trace_id_from_pending_links("conv-unknown", ORG, PROJ)

        assert result is None

    def test_returns_none_when_cache_empty(self):
        result = get_trace_id_from_pending_links("conv-1", ORG, PROJ)

        assert result is None

    def test_returns_first_matching_trace_id(self):
        """When multiple traces map to different conversations, return the right one."""
        register_pending_conversation_link("trace-1", "conv-1", ORG, PROJ)
        register_pending_conversation_link("trace-2", "conv-2", ORG, PROJ)
        register_pending_conversation_link("trace-3", "conv-3", ORG, PROJ)

        assert get_trace_id_from_pending_links("conv-2", ORG, PROJ) == "trace-2"

    def test_ignores_stale_entries(self):
        """Stale entries are evicted on register; verify lookup still works."""
        stale_time = time.monotonic() - _CACHE_TTL - 1
        _cache._pending_links[_k("stale-trace")] = PendingConversationLink(
            conversation_id="conv-stale",
            registered_at=stale_time,
        )
        # Register a fresh entry, which triggers eviction of stale ones
        register_pending_conversation_link("fresh-trace", "conv-fresh", ORG, PROJ)

        assert get_trace_id_from_pending_links("conv-stale", ORG, PROJ) is None
        assert get_trace_id_from_pending_links("conv-fresh", ORG, PROJ) == "fresh-trace"


# ---------------------------------------------------------------
# 2. Mapped output injection
# ---------------------------------------------------------------


@pytest.mark.unit
class TestRegisterPendingOutput:
    """Tests for register_pending_output()."""

    def test_parks_output_in_cache(self):
        register_pending_output("trace-1", "Hello, world!", ORG, PROJ, "Hello")

        assert _outputs("trace-1") == ["Hello, world!"]

    def test_keeps_the_outputs_of_earlier_turns(self):
        register_pending_output("trace-1", "first output", ORG, PROJ, "Hello")
        register_pending_output("trace-1", "second output", ORG, PROJ, "And then?")

        assert _outputs("trace-1") == ["first output", "second output"]


@pytest.mark.unit
class TestInjectPendingOutput:
    """Tests for inject_pending_output()."""

    @staticmethod
    def _make_span(
        trace_id="trace-1",
        span_id="span-1",
        parent_span_id=None,
        attributes=None,
    ):
        """Create a minimal span-like object."""
        return SimpleNamespace(
            trace_id=trace_id,
            span_id=span_id,
            parent_span_id=parent_span_id,
            status_code="OK",
            start_time=datetime.now(timezone.utc),
            end_time=datetime.now(timezone.utc),
            attributes=attributes if attributes is not None else {},
        )

    def test_injects_into_root_span_with_input(self):
        register_pending_output("trace-1", "Mapped output text", ORG, PROJ, "Hello")

        span = self._make_span(
            attributes={"rhesis.conversation.input": "Hello"},
        )

        count = inject_pending_output([span], ORG, PROJ)

        assert count == 1
        assert span.attributes["rhesis.conversation.output"] == "Mapped output text"

    def test_skips_child_spans(self):
        """Output should only be injected into root spans (no parent)."""
        register_pending_output("trace-1", "Output", ORG, PROJ, "Hello")

        child_span = self._make_span(
            parent_span_id="parent-123",
            attributes={"rhesis.conversation.input": "Hello"},
        )

        count = inject_pending_output([child_span], ORG, PROJ)

        assert count == 0
        assert "rhesis.conversation.output" not in child_span.attributes

    def test_skips_spans_without_input(self):
        """Spans that don't carry conversation.input should not get output."""
        register_pending_output("trace-1", "Output", ORG, PROJ, "Hello")

        span = self._make_span(attributes={})

        count = inject_pending_output([span], ORG, PROJ)

        assert count == 0

    def test_does_not_overwrite_existing_output(self):
        """If output is already present, don't overwrite it."""
        register_pending_output("trace-1", "New output", ORG, PROJ, "Hello")

        span = self._make_span(
            attributes={
                "rhesis.conversation.input": "Hello",
                "rhesis.conversation.output": "Existing output",
            },
        )

        count = inject_pending_output([span], ORG, PROJ)

        assert count == 0
        assert span.attributes["rhesis.conversation.output"] == "Existing output"

    def test_an_output_stays_with_the_first_span_that_got_it(self):
        register_pending_output("trace-1", "Output", ORG, PROJ, "Hello")

        injected = []
        for span_id in ("first", "second", "first"):
            span = self._make_span(
                span_id=span_id, attributes={"rhesis.conversation.input": "Hello"}
            )
            injected.append(inject_pending_output([span], ORG, PROJ))

        assert injected == [1, 0, 1]

    def test_no_match_returns_zero(self):
        register_pending_output("trace-other", "Output", ORG, PROJ, "Hello")

        span = self._make_span(
            trace_id="trace-unrelated",
            attributes={"rhesis.conversation.input": "Hello"},
        )

        count = inject_pending_output([span], ORG, PROJ)

        assert count == 0
        # Unmatched entry should remain
        assert _outputs("trace-other") == ["Output"]

    def test_truncates_output_at_10000_chars(self):
        long_output = "x" * 20000
        register_pending_output("trace-1", long_output, ORG, PROJ, "Hello")

        span = self._make_span(
            attributes={"rhesis.conversation.input": "Hello"},
        )

        inject_pending_output([span], ORG, PROJ)

        assert len(span.attributes["rhesis.conversation.output"]) == 10000

    def test_multiple_spans_same_trace(self):
        """Only the root span with input gets the output; child spans are skipped."""
        register_pending_output("trace-1", "Output", ORG, PROJ, "Hello")

        root_span = self._make_span(
            span_id="root",
            attributes={"rhesis.conversation.input": "Hello"},
        )
        child_span = self._make_span(
            span_id="child",
            parent_span_id="root",
            attributes={"rhesis.conversation.input": "Hello"},
        )

        count = inject_pending_output([root_span, child_span], ORG, PROJ)

        assert count == 1
        assert "rhesis.conversation.output" in root_span.attributes
        assert "rhesis.conversation.output" not in child_span.attributes

    def test_empty_spans_returns_zero(self):
        register_pending_output("trace-1", "Output", ORG, PROJ, "Hello")

        count = inject_pending_output([], ORG, PROJ)

        assert count == 0


# ---------------------------------------------------------------
# TTL eviction
# ---------------------------------------------------------------


@pytest.mark.unit
def test_files_reach_a_turn_that_joined_its_conversations_trace():
    register_pending_files("own-trace", [{"id": str(uuid.uuid4())}], ORG, PROJ)
    root = SimpleNamespace(
        id=uuid.uuid4(),
        trace_id="conversations-trace",
        source_trace_id="own-trace",
        parent_span_id=None,
        organization_id=ORG,
        project_id=PROJ,
    )

    with patch("rhesis.backend.app.crud.file.link_file_to_entity") as link:
        assert apply_pending_files(Mock(), [root]) == 1

    assert link.call_args.kwargs["entity_id"] == root.id


@pytest.mark.unit
class TestEvictStale:
    """Tests for _evict_stale() TTL eviction."""

    def test_evicts_stale_entries(self):
        """Entries older than _CACHE_TTL should be removed."""
        stale_time = time.monotonic() - _CACHE_TTL - 1

        _cache._pending_links[_k("stale-trace")] = PendingConversationLink(
            conversation_id="old",
            registered_at=stale_time,
        )
        _cache._pending_links[_k("fresh-trace")] = PendingConversationLink(
            conversation_id="new",
            registered_at=time.monotonic(),
        )

        _evict_stale(_cache._pending_links)

        assert _k("stale-trace") not in _cache._pending_links
        assert _k("fresh-trace") in _cache._pending_links

    def test_keeps_fresh_entries(self):
        """Entries within TTL should be kept."""
        _cache._pending_links[_k("fresh")] = PendingConversationLink(
            conversation_id="data",
            registered_at=time.monotonic(),
        )

        _evict_stale(_cache._pending_links)

        assert _k("fresh") in _cache._pending_links

    def test_eviction_triggered_on_register(self):
        """Registering a new entry should trigger eviction of stale ones."""
        stale = ParkedTurn("Hello", "old", 1, parked_at=time.time() - _CACHE_TTL - 1)
        _cache._parked_turns.append((_k("stale"), stale))

        register_pending_output("new-trace", "new output", ORG, PROJ, "Hello")

        assert _outputs("stale") == []
        assert _outputs("new-trace") == ["new output"]

    def test_eviction_on_conversation_link_register(self):
        """Registering a conversation link should trigger eviction."""
        stale_time = time.monotonic() - _CACHE_TTL - 1
        _cache._pending_links[_k("stale")] = PendingConversationLink(
            conversation_id="conv-old",
            registered_at=stale_time,
        )

        register_pending_conversation_link("new-trace", "conv-new", ORG, PROJ)

        assert _k("stale") not in _cache._pending_links
        assert _k("new-trace") in _cache._pending_links


# ---------------------------------------------------------------
# ConversationLinkingCache class tests
# ---------------------------------------------------------------


@pytest.mark.unit
class TestConversationLinkingCacheInMemory:
    """Tests for ConversationLinkingCache in in-memory mode."""

    def test_initialize_without_redis(self):
        """Cache initializes in memory-only mode when Redis is unavailable."""
        cache = ConversationLinkingCache()
        with (
            patch.dict("os.environ", {"BROKER_URL": "redis://invalid:9999/0"}),
            patch(
                "rhesis.backend.app.services.cache._create_redis_client",
                side_effect=ConnectionError("unavailable"),
            ),
        ):
            cache.initialize()

        assert cache._initialized is True
        assert cache._redis is None

    def test_register_and_lookup_link(self):
        """Register a link and look it up by conversation_id."""
        cache = ConversationLinkingCache()
        cache._initialized = True  # skip Redis init

        cache.register_link(ORG, PROJ, "trace-1", "conv-1")
        result = cache.get_trace_id_for_conversation(ORG, PROJ, "conv-1")

        assert result == "trace-1"

    def test_register_and_pop_link(self):
        """Register a link, then pop it by trace_id."""
        cache = ConversationLinkingCache()
        cache._initialized = True

        cache.register_link(ORG, PROJ, "trace-1", "conv-1")
        matched = cache.pop_links_for_traces(ORG, PROJ, ["trace-1", "trace-2"])

        assert len(matched) == 1
        assert matched[0] == ("trace-1", "conv-1")
        # Should be removed after pop
        assert cache.get_trace_id_for_conversation(ORG, PROJ, "conv-1") is None


@pytest.mark.unit
class TestConversationLinkingCacheRedis:
    """Tests for ConversationLinkingCache with mocked Redis."""

    @staticmethod
    def _make_cache_with_redis():
        """Create a cache instance with a mocked Redis client."""
        cache = ConversationLinkingCache()
        cache._initialized = True
        cache._redis = MagicMock()
        return cache

    def test_register_link_writes_to_redis(self):
        cache = self._make_cache_with_redis()
        pipe = MagicMock()
        cache._redis.pipeline.return_value = pipe

        cache.register_link(ORG, PROJ, "trace-1", "conv-1")

        cache._redis.pipeline.assert_called_once()
        assert pipe.set.call_count == 2

        # Verify the pending key
        pending_call = pipe.set.call_args_list[0]
        assert pending_call[0][0] == "convlink:v2:pending:org-1:proj-1:trace-1"
        payload = json.loads(pending_call[0][1])
        assert payload == {"conversation_id": "conv-1", "endpoint_id": None}

        # Verify the reverse key
        reverse_call = pipe.set.call_args_list[1]
        assert reverse_call[0][0] == "convlink:v2:reverse:org-1:proj-1:conv-1"
        assert reverse_call[0][1] == "trace-1"

        pipe.execute.assert_called_once()

    def test_get_trace_id_reads_from_redis(self):
        cache = self._make_cache_with_redis()
        cache._redis.get.return_value = "trace-1"

        result = cache.get_trace_id_for_conversation(ORG, PROJ, "conv-1")

        assert result == "trace-1"
        cache._redis.get.assert_called_once_with("convlink:v2:reverse:org-1:proj-1:conv-1")

    def test_get_trace_id_returns_none_for_miss(self):
        cache = self._make_cache_with_redis()
        cache._redis.get.return_value = None

        result = cache.get_trace_id_for_conversation(ORG, PROJ, "conv-unknown")

        assert result is None

    def test_pop_links_fetches_and_deletes_redis_keys(self):
        cache = self._make_cache_with_redis()
        payload = json.dumps({"conversation_id": "conv-1", "organization_id": "org-1"})
        cache._redis.mget.return_value = [payload, None]

        matched = cache.pop_links_for_traces(ORG, PROJ, ["trace-1", "trace-2"])

        assert len(matched) == 1
        assert matched[0] == ("trace-1", "conv-1")
        cache._redis.delete.assert_called_once_with(
            "convlink:v2:pending:org-1:proj-1:trace-1",
            "convlink:v2:reverse:org-1:proj-1:conv-1",
        )

    def test_redis_failure_falls_back_to_memory(self):
        """When Redis raises an exception, operations fall back to in-memory."""
        cache = self._make_cache_with_redis()
        cache._redis.pipeline.side_effect = ConnectionError("Redis down")

        # Should not raise — falls back to memory
        cache.register_link(ORG, PROJ, "trace-1", "conv-1")

        assert _k("trace-1") in cache._pending_links
        assert cache._pending_links[_k("trace-1")].conversation_id == "conv-1"

    def test_a_turn_redis_did_not_take_may_have_a_stored_root_span(self):
        cache = self._make_cache_with_redis()
        cache._redis.pipeline.side_effect = ConnectionError("Redis down")

        assert cache.park_turn(ORG, PROJ, "trace-1", ParkedTurn("Hi", "Hello!", seconds=1))
        assert len(cache._parked_turns) == 1

    def test_redis_read_failure_falls_back_to_memory(self):
        """When Redis GET fails, reverse lookup falls back to in-memory."""
        cache = self._make_cache_with_redis()
        # Pre-populate memory cache
        cache._pending_links[_k("trace-1")] = PendingConversationLink(
            conversation_id="conv-1",
            registered_at=time.monotonic(),
        )
        cache._redis.get.side_effect = ConnectionError("Redis down")

        result = cache.get_trace_id_for_conversation(ORG, PROJ, "conv-1")

        assert result == "trace-1"

    def test_close_closes_redis(self):
        cache = self._make_cache_with_redis()

        cache.close()

        cache._redis is None  # noqa: B015


@pytest.mark.unit
class TestConversationLinkingCacheReconnect:
    """A failed startup connect is retried on use, and parked entries move to Redis."""

    def test_later_calls_use_redis_once_it_is_back(self, monkeypatch):
        cache = ConversationLinkingCache()
        monkeypatch.setattr(
            "rhesis.backend.app.services.telemetry.conversation_linking._cache", cache
        )
        with patch(
            "rhesis.backend.app.services.cache._create_redis_client",
            side_effect=ConnectionError("unavailable"),
        ):
            cache.initialize()
        register_pending_conversation_link("trace-1", "conv-1", ORG, PROJ)
        register_pending_output("trace-1", "parked output", ORG, PROJ, "Hello")

        mock_redis = MagicMock()
        mock_redis.get.return_value = "trace-1"
        mock_redis.pipeline.return_value.execute.return_value = [0, None]
        cache._retry_at = 0.0
        with patch(
            "rhesis.backend.app.services.cache._create_redis_client", return_value=mock_redis
        ):
            register_pending_output("trace-2", "new output", ORG, PROJ, "Hello")

        pipe = mock_redis.pipeline.return_value
        pipe_keys = [c.args[0] for c in pipe.set.call_args_list]
        assert pipe_keys == [
            "convlink:v2:pending:org-1:proj-1:trace-1",
            "convlink:v2:reverse:org-1:proj-1:conv-1",
        ]
        turn_keys = [c.args[0] for c in pipe.zadd.call_args_list]
        assert turn_keys == [
            "convlink:v2:turns:org-1:proj-1:trace-1",
            "convlink:v2:turns:org-1:proj-1:trace-2",
        ]
        assert cache._pending_links == {}
        assert cache._parked_turns == []

        assert get_trace_id_from_pending_links("conv-1", ORG, PROJ) == "trace-1"
        mock_redis.get.assert_called_once_with("convlink:v2:reverse:org-1:proj-1:conv-1")
