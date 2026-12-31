"""Deferred linking for conversation traces.

Three separate concerns are handled here, each with its own cache:

1. **Conversation ID linking** (first-turn only)
   Stateful endpoints generate a session/conversation ID in their
   response.  The first turn's trace is stored with
   ``conversation_id=NULL`` because the ID wasn't known yet.  After
   invocation, the backend discovers the ID and tries an immediate
   UPDATE.  If the SDK spans haven't arrived yet (async export), the
   mapping is parked and applied when the spans are ingested.

2. **Mapped output injection** (every SDK turn)
   The SDK tracer sets ``rhesis.conversation.input`` per-span, but
   cannot set ``rhesis.conversation.output`` because it only has the
   raw function return value — not the response-mapped output.  The
   backend parks the mapped output after invocation and adds it to
   the turn's root span.

   All turns of a conversation share one trace id, so a turn is parked
   with its question.  A root span gets a turn that can be its own
   (``_match``) and keeps it, unless the one that its function
   returned comes later.

3. **Input file linking** (SDK turns with file attachments)
   When a test includes file attachments, the files are available at
   invocation time but the SDK trace record hasn't been created yet.
   The backend parks the file metadata after invocation and creates
   ``File`` records linked to the stored ``Trace`` when the SDK spans
   arrive at the telemetry ingest endpoint — after storage.

Caches are stored in Redis (shared across workers/replicas) with an
automatic in-memory fallback when Redis is unavailable (e.g. local
development without Redis).

**Why the SDK path needs deferred injection (vs. REST):**
REST/WebSocket endpoints (see ``tracing.py``) create their trace span
synchronously inside ``create_invocation_trace()``, so both input and
output are available when the span is constructed — no caching needed.
SDK endpoints, however, emit spans asynchronously via the SDK's
``BatchSpanProcessor``.  This module bridges that gap by parking the
output/files and injecting them when the spans arrive.

An output can also come after its spans, since a test run flushes them
before the SDK returns the reply.  So ingest looks for a parked turn before
it stores a root span and again after the commit, and leaves a note if the
span's own may still come.  An invoker that finds the note when it parks the
turn looks for the stored root span (``link_pending_output``).
"""

import json
import logging
import math
import time
import uuid
from dataclasses import asdict, dataclass, field
from functools import partial
from typing import Any, Callable, Dict, List, NamedTuple, Optional, Set, Tuple

from rhesis.telemetry.attributes import AIAttributes
from rhesis.telemetry.constants import ConversationContext
from rhesis.telemetry.schemas import StatusCode
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.crud.telemetry import (
    recent_root_spans,
    set_conversation_output,
    update_conversation_id_for_trace,
)
from rhesis.backend.app.database import get_db_with_tenant_variables
from rhesis.backend.app.services.cache import RedisBackedCache
from rhesis.backend.app.services.redis_constants import RedisDatabase
from rhesis.backend.app.utils.crud_utils import clean_strings_recursive

logger = logging.getLogger(__name__)

_CACHE_TTL = 120  # seconds

_INPUT_KEY = ConversationContext.SpanAttributes.CONVERSATION_INPUT
_OUTPUT_KEY = ConversationContext.SpanAttributes.CONVERSATION_OUTPUT

# A span limit can cut a long question. One shorter than this counts as whole.
_SHORTEST_CUT = 100


# ---------------------------------------------------------------
# Data classes
# ---------------------------------------------------------------


class PendingConversationLink(NamedTuple):
    """A deferred conversation-id-to-trace mapping awaiting span arrival."""

    conversation_id: str
    registered_at: float
    endpoint_id: Optional[str] = None


@dataclass
class ParkedTurn:
    """A turn's mapped output, waiting for the root span that the SDK records for the turn."""

    question: str
    output: str
    seconds: float  # how long the call took
    id: str = field(default_factory=lambda: uuid.uuid4().hex)
    parked_at: float = field(default_factory=time.time)
    root_span_id: Optional[str] = None  # the root span that has this turn

    def fits(self, root: Any) -> bool:
        """Whether ``root`` can be this turn's root span."""
        asked = _question(root.attributes[_INPUT_KEY])
        is_cut = len(asked) >= _SHORTEST_CUT and self.question.startswith(asked)
        # One that ran for longer than the call is an earlier turn's, which timed out.
        # One second of slack, as the SDK's clock measured it.
        ran = (root.end_time - root.start_time).total_seconds()
        return (asked == self.question or is_cut) and ran <= self.seconds + 1

    def is_returned_by(self, root: Any) -> bool:
        """Whether the function returned this turn's reply, as ``root`` recorded it."""
        return _is_in(self.output, _returned(root))


class PendingFiles(NamedTuple):
    """Input files waiting to be linked to a Trace when SDK spans arrive."""

    files_json: str
    registered_at: float


# In-memory entries are keyed by (organization_id, project_id, trace_id).
ScopedKey = Tuple[str, str, str]


# ---------------------------------------------------------------
# Redis key prefixes
# ---------------------------------------------------------------

# Every key carries the owning org and project, so tenants that reuse a
# conversation or trace id never see each other's entries. The "v2" segment
# keeps these apart from the un-scoped keys written by older releases.
_PREFIX_PENDING = "convlink:v2:pending:"
_PREFIX_REVERSE = "convlink:v2:reverse:"
_PREFIX_TURNS = "convlink:v2:turns:"  # per trace, a sorted set of its turns by time
_PREFIX_ROOTS = "convlink:v2:roots:"  # per trace, a hash of turn id to root span id
_PREFIX_WAITING = "convlink:v2:waiting:"  # per trace, a note that a root span came without a turn
_PREFIX_RETURNED = "convlink:v2:returned:"  # per trace, a result whose root span has another reply
_PREFIX_FILES = "convlink:v2:files:"


def _key(prefix: str, organization_id: str, project_id: str, item_id: str) -> str:
    return f"{prefix}{organization_id}:{project_id}:{item_id}"


def _conversation_key(conversation_id: str, endpoint_id: Optional[str]) -> str:
    """Reverse-lookup key: two endpoints returning the same conversation id stay apart."""
    return f"{endpoint_id}:{conversation_id}" if endpoint_id else conversation_id


def _scope(organization_id: Any, project_id: Any) -> Optional[Tuple[str, str]]:
    """Stringify a tenant scope, or None when either part is missing.

    Callers pass raw ids (UUID, str or None), so a missing id never becomes
    the literal string "None" and a shared fake scope.
    """
    if not organization_id or not project_id:
        return None
    return str(organization_id), str(project_id)


class ConversationLinkingCache(RedisBackedCache):
    """Redis-backed cache with in-memory fallback for conversation linking.

    Uses synchronous redis.Redis (not asyncio) because all callers are sync.
    Falls back to process-local dicts when Redis is unavailable. Every entry
    is scoped to an (organization_id, project_id) pair; lookups only see
    entries in the caller's scope.
    """

    def __init__(self) -> None:
        super().__init__(
            redis_db=RedisDatabase.CONVERSATION_LINKING,
            cache_name="conversation-linking",
            ttl=_CACHE_TTL,
        )
        self._pending_links: Dict[ScopedKey, PendingConversationLink] = {}
        self._parked_turns: List[Tuple[ScopedKey, ParkedTurn]] = []
        self._pending_files: Dict[ScopedKey, PendingFiles] = {}

    def _on_reconnect(self) -> None:
        # Lookups read Redis now, so entries parked here would never be found.
        with self._lock:
            for pending in (self._pending_links, self._pending_files):
                _evict_stale(pending)
            links, self._pending_links = self._pending_links, {}
            turns, self._parked_turns = self._fresh_turns(), []
            files, self._pending_files = self._pending_files, {}
        for (org, project, trace_id), link in links.items():
            self.register_link(org, project, trace_id, link.conversation_id, link.endpoint_id)
        for (org, project, trace_id), turn in turns:
            self.park_turn(org, project, trace_id, turn)
        for (org, project, trace_id), entry in files.items():
            self.register_files(org, project, trace_id, entry.files_json)

    # -----------------------------------------------------------
    # Conversation link methods
    # -----------------------------------------------------------

    def register_link(
        self,
        organization_id: str,
        project_id: str,
        trace_id: str,
        conversation_id: str,
        endpoint_id: Optional[str] = None,
    ) -> None:
        """Park a conversation-id link for deferred application."""
        if self._using_redis:
            try:
                pipe = self._redis.pipeline()
                pipe.set(
                    _key(_PREFIX_PENDING, organization_id, project_id, trace_id),
                    json.dumps({"conversation_id": conversation_id, "endpoint_id": endpoint_id}),
                    ex=_CACHE_TTL,
                )
                pipe.set(
                    _key(
                        _PREFIX_REVERSE,
                        organization_id,
                        project_id,
                        _conversation_key(conversation_id, endpoint_id),
                    ),
                    trace_id,
                    ex=_CACHE_TTL,
                )
                pipe.execute()
                return
            except Exception as exc:
                logger.warning(
                    f"Redis write failed for register_link, falling back to memory: {exc}"
                )

        with self._lock:
            self._pending_links[(organization_id, project_id, trace_id)] = PendingConversationLink(
                conversation_id=conversation_id,
                registered_at=time.monotonic(),
                endpoint_id=endpoint_id,
            )
            _evict_stale(self._pending_links)

    def get_trace_id_for_conversation(
        self,
        organization_id: str,
        project_id: str,
        conversation_id: str,
        endpoint_id: Optional[str] = None,
    ) -> Optional[str]:
        """Reverse-lookup: find the trace_id parked for a conversation in this scope."""
        if self._using_redis:
            try:
                result = self._redis.get(
                    _key(
                        _PREFIX_REVERSE,
                        organization_id,
                        project_id,
                        _conversation_key(conversation_id, endpoint_id),
                    )
                )
                if result is not None:
                    return result
            except Exception as exc:
                logger.warning(
                    "Redis read failed for get_trace_id_for_conversation, "
                    f"falling back to memory: {exc}"
                )

        with self._lock:
            for (org, project, tid), link in self._pending_links.items():
                if (
                    org == organization_id
                    and project == project_id
                    and link.conversation_id == conversation_id
                    and link.endpoint_id == endpoint_id
                ):
                    return tid
        return None

    def pop_links_for_traces(
        self,
        organization_id: str,
        project_id: str,
        trace_ids: List[str],
    ) -> List[Tuple[str, str]]:
        """Pop pending links in this scope for any of the given trace_ids.

        Returns a list of (trace_id, conversation_id) tuples.
        """
        if self._using_redis:
            try:
                return self._pop_links_redis(organization_id, project_id, trace_ids)
            except Exception as exc:
                logger.warning(
                    f"Redis read failed for pop_links_for_traces, falling back to memory: {exc}"
                )

        matched = []
        with self._lock:
            for tid in trace_ids:
                link = self._pending_links.pop((organization_id, project_id, tid), None)
                if link is not None:
                    matched.append((tid, link.conversation_id))
        return matched

    def _pop_links_redis(
        self,
        organization_id: str,
        project_id: str,
        trace_ids: List[str],
    ) -> List[Tuple[str, str]]:
        """Fetch and delete pending link keys from Redis."""
        keys = [_key(_PREFIX_PENDING, organization_id, project_id, tid) for tid in trace_ids]
        values = self._redis.mget(keys)

        matched = []
        delete_keys: List[str] = []
        for tid, key, val in zip(trace_ids, keys, values, strict=True):
            if val is None:
                continue
            link = json.loads(val)
            conversation_id = link["conversation_id"]
            matched.append((tid, conversation_id))
            delete_keys.append(key)
            reverse = _conversation_key(conversation_id, link.get("endpoint_id"))
            delete_keys.append(_key(_PREFIX_REVERSE, organization_id, project_id, reverse))

        if delete_keys:
            self._redis.delete(*delete_keys)

        return matched

    # -----------------------------------------------------------
    # Turn methods
    # -----------------------------------------------------------

    def park_turn(
        self, organization_id: str, project_id: str, trace_id: str, turn: ParkedTurn
    ) -> bool:
        """Keep a turn for ``_CACHE_TTL``, however long its conversation goes on.

        Returns whether its root span may have come already.
        """
        key = (organization_id, project_id, trace_id)
        if self._using_redis:
            try:
                turns_key = _key(_PREFIX_TURNS, *key)
                pipe = self._redis.pipeline()
                pipe.zadd(turns_key, {json.dumps(asdict(turn)): turn.parked_at})
                pipe.zremrangebyscore(turns_key, "-inf", time.time() - _CACHE_TTL)
                pipe.expire(turns_key, _CACHE_TTL)
                pipe.exists(_key(_PREFIX_WAITING, *key))
                pipe.get(_key(_PREFIX_RETURNED, *key))
                waiting, returned = pipe.execute()[-2:]
                return bool(waiting) or _is_in(turn.output, returned or "")
            except Exception as exc:
                logger.warning(f"Redis write failed for park_turn, falling back to memory: {exc}")

        with self._lock:
            self._parked_turns = [*self._fresh_turns(), (key, turn)]
        return True  # ingest runs in another process, so it can't leave a note here

    def turns_of(
        self, organization_id: str, project_id: str, roots: List[Any]
    ) -> List[Optional[ParkedTurn]]:
        """The turn that each root span belongs to, None where none is parked.

        A turn stays with the root span that got it first. So a retry, a resent batch, and
        ingest and the invoker asking at the same moment all get the same answer. Only a
        root span whose function returned another reply swaps its turn, once the one with
        that reply is parked. A root span that still waits for its turn leaves the note
        that ``park_turn`` looks for.
        """
        keys = [(organization_id, project_id, _arrived_under(root)) for root in roots]
        if self._using_redis:
            try:
                turns = self._load_turns(set(keys))
                found = [
                    _match(root, turns[key], partial(self._claim, key))
                    for key, root in zip(keys, roots, strict=True)
                ]
                notes = {}
                for key, root, turn in zip(keys, roots, found, strict=True):
                    returned = _returned(root)
                    if turn and returned and not turn.is_returned_by(root):
                        notes[_key(_PREFIX_RETURNED, *key)] = returned
                    elif not turn and _OUTPUT_KEY not in root.attributes:
                        notes[_key(_PREFIX_WAITING, *key)] = "1"
                self._pipeline_set(notes)
                return found
            except Exception as exc:
                logger.warning(f"Redis read failed for turns_of, falling back to memory: {exc}")

        with self._lock:
            fresh = self._fresh_turns()
            return [
                _match(
                    root,
                    [turn for turn_key, turn in fresh if turn_key == key],
                    lambda root, *_: root.span_id,
                )
                for key, root in zip(keys, roots, strict=True)
            ]

    def _fresh_turns(self) -> List[Tuple[ScopedKey, ParkedTurn]]:
        """The turns in memory that have not expired (caller holds lock)."""
        since = time.time() - _CACHE_TTL
        return [(key, turn) for key, turn in self._parked_turns if turn.parked_at >= since]

    def _load_turns(self, keys: Set[ScopedKey]) -> Dict[ScopedKey, List[ParkedTurn]]:
        """Each trace's turns in Redis, oldest first, with the root spans that have them."""
        pipe = self._redis.pipeline()
        for key in keys:
            pipe.zrangebyscore(_key(_PREFIX_TURNS, *key), time.time() - _CACHE_TTL, "+inf")
            pipe.hgetall(_key(_PREFIX_ROOTS, *key))
        results = pipe.execute()

        loaded = {}
        for key, members, root_ids in zip(keys, results[::2], results[1::2], strict=True):
            loaded[key] = [ParkedTurn(**json.loads(member)) for member in members]
            for turn in loaded[key]:
                turn.root_span_id = root_ids.get(turn.id, turn.root_span_id)
        return loaded

    def _claim(self, key: ScopedKey, root: Any, turn: ParkedTurn, had: List[ParkedTurn]) -> str:
        """Give a free turn to ``root``, and return the root span that has it now.

        If ``root`` gets it, the ones that it ``had`` are free again."""
        roots_key = _key(_PREFIX_ROOTS, *key)
        pipe = self._redis.pipeline()
        pipe.hsetnx(roots_key, turn.id, root.span_id)
        pipe.expire(roots_key, _CACHE_TTL)
        pipe.hget(roots_key, turn.id)
        root_span_id = pipe.execute()[-1]
        if had and root_span_id == root.span_id:
            self._redis.hdel(roots_key, *[turn.id for turn in had])
        return root_span_id

    def _pop_plain_redis(
        self,
        prefix: str,
        organization_id: str,
        project_id: str,
        trace_ids: List[str],
    ) -> Dict[str, str]:
        """Fetch and delete string values stored per trace_id in this scope."""
        keys = [_key(prefix, organization_id, project_id, tid) for tid in trace_ids]
        values = self._redis.mget(keys)

        matched = {}
        delete_keys = []
        for tid, key, val in zip(trace_ids, keys, values, strict=True):
            if val is not None:
                matched[tid] = val
                delete_keys.append(key)

        if delete_keys:
            self._redis.delete(*delete_keys)

        return matched

    # -----------------------------------------------------------
    # File methods
    # -----------------------------------------------------------

    def register_files(
        self,
        organization_id: str,
        project_id: str,
        trace_id: str,
        files_json: str,
    ) -> None:
        """Park input files for deferred creation when SDK spans arrive."""
        if self._using_redis:
            try:
                self._redis.set(
                    _key(_PREFIX_FILES, organization_id, project_id, trace_id),
                    files_json,
                    ex=_CACHE_TTL,
                )
                return
            except Exception as exc:
                logger.warning(
                    f"Redis write failed for register_files, falling back to memory: {exc}"
                )

        with self._lock:
            self._pending_files[(organization_id, project_id, trace_id)] = PendingFiles(
                files_json=files_json,
                registered_at=time.monotonic(),
            )
            _evict_stale(self._pending_files)

    def pop_files_for_traces(
        self,
        organization_id: str,
        project_id: str,
        trace_ids: List[str],
    ) -> Dict[str, str]:
        """Pop pending files in this scope for any of the given trace_ids.

        Returns dict of {trace_id: files_json}.
        """
        if self._using_redis:
            try:
                return self._pop_plain_redis(_PREFIX_FILES, organization_id, project_id, trace_ids)
            except Exception as exc:
                logger.warning(
                    f"Redis read failed for pop_files_for_traces, falling back to memory: {exc}"
                )

        matched = {}
        with self._lock:
            for tid in trace_ids:
                entry = self._pending_files.pop((organization_id, project_id, tid), None)
                if entry is not None:
                    matched[tid] = entry.files_json
        return matched


# ---------------------------------------------------------------
# Module-level singleton and public API
# ---------------------------------------------------------------

_cache = ConversationLinkingCache()


def initialize_cache() -> None:
    """Initialize the conversation linking cache (call at app startup)."""
    _cache.initialize()


def _get_cache() -> ConversationLinkingCache:
    _cache._reconnect_if_due()
    return _cache


# ---------------------------------------------------------------
# 1. Conversation ID linking (first-turn patching)
# ---------------------------------------------------------------


def register_pending_conversation_link(
    trace_id: str,
    conversation_id: str,
    organization_id: Any,
    project_id: Any,
    endpoint_id: Any = None,
) -> None:
    """Park a conversation-id link for deferred application.

    Called when ``update_conversation_id_for_trace()`` returns 0
    because the SDK's spans have not been ingested yet.
    """
    scope = _scope(organization_id, project_id)
    if scope is None:
        return
    _get_cache().register_link(*scope, trace_id, conversation_id, _optional_str(endpoint_id))
    logger.debug(
        f"[CONVERSATION_LINKING] Parked pending link: "
        f"trace_id={trace_id}, conversation_id={conversation_id}"
    )


def get_trace_id_from_pending_links(
    conversation_id: str,
    organization_id: Any,
    project_id: Any,
    endpoint_id: Any = None,
) -> Optional[str]:
    """Look up a trace_id from the pending conversation links cache.

    When Turn 1's spans haven't been ingested yet, the DB query in
    ``get_trace_id_for_conversation()`` returns None.  But the
    trace_id -> conversation_id mapping was already parked by
    ``_link_first_turn_trace()`` in the same request.  This function
    does a reverse lookup so Turn 2 can find and reuse Turn 1's
    trace_id without waiting for span ingestion.

    Only links parked under the caller's organization and project are
    visible, and with an endpoint only links that endpoint parked. Returns the
    trace_id if found, None otherwise.
    """
    scope = _scope(organization_id, project_id)
    if scope is None:
        return None
    return _get_cache().get_trace_id_for_conversation(
        *scope, conversation_id, _optional_str(endpoint_id)
    )


def _optional_str(value: Any) -> Optional[str]:
    return str(value) if value else None


def _arrived_under(span: Any) -> str:
    """The trace id that whoever made the call knows the span by. Ingest may have moved the
    span's turn onto its conversation's trace since."""
    return getattr(span, "source_trace_id", None) or span.trace_id


def _trace_ids_by_scope(stored_spans: List[models.Trace]) -> Dict[Tuple[str, str], List[str]]:
    """Group trace_ids by the (organization_id, project_id) on the stored rows."""
    grouped: Dict[Tuple[str, str], set] = {}
    for span in stored_spans:
        if span.organization_id is None or span.project_id is None:
            continue
        scope = (str(span.organization_id), str(span.project_id))
        grouped.setdefault(scope, set()).add(_arrived_under(span))
    return {scope: list(trace_ids) for scope, trace_ids in grouped.items()}


def apply_pending_conversation_links(
    db: Session,
    stored_spans: List[models.Trace],
) -> int:
    """Apply parked conversation-id links for recently stored spans.

    Called by the post-ingest job after spans are committed, with ``db``
    already bound to the ingesting tenant. The cache scope comes from the
    stored trace rows, never from the cache entry. A link waits for its trace's root span:
    until then the next turn finds the trace through the cache.
    Returns the total number of span rows updated.
    """
    roots = [span for span in stored_spans if span.parent_span_id is None]
    if not roots:
        return 0

    cache = _get_cache()
    total = 0
    for (organization_id, project_id), trace_ids in _trace_ids_by_scope(roots).items():
        matched = cache.pop_links_for_traces(organization_id, project_id, trace_ids)
        for trace_id, conversation_id in matched:
            count = update_conversation_id_for_trace(db, trace_id, conversation_id, organization_id)
            total += count
            logger.info(
                f"[CONVERSATION_LINKING] Applied pending link: "
                f"trace_id={trace_id}, "
                f"conversation_id={conversation_id}, "
                f"updated={count} spans"
            )

    return total


# ---------------------------------------------------------------
# 2. Mapped output injection (per-turn)
# ---------------------------------------------------------------


def register_pending_output(
    trace_id: str,
    mapped_output: str,
    organization_id: Any,
    project_id: Any,
    mapped_input: str,
    seconds: float = math.inf,
) -> bool:
    """Park a turn's mapped output for the turn's root span.

    Called by ``SdkEndpointInvoker.invoke()`` after response mapping.
    The SDK tracer already stamps ``rhesis.conversation.input`` on
    each root span — only the output needs to be added by the
    backend. ``mapped_input`` is that same question; with ``seconds``,
    how long the call took, it tells the turns of one trace apart.
    Park an empty output too, or that turn's root span gets the next
    turn with the same question. ``organization_id``/``project_id``
    must be the scope the spans will be ingested under.

    Returns whether that root span may be stored already. If so, call
    ``link_pending_output``, as ingest may not come back for the output.
    """
    scope = _scope(organization_id, project_id)
    if scope is None:
        return False
    output = mapped_output[: ConversationContext.MAX_IO_LENGTH]
    turn = ParkedTurn(_question(mapped_input), output, seconds)
    may_be_stored = _get_cache().park_turn(*scope, trace_id, turn)
    logger.debug(f"[CONVERSATION_IO] Parked pending output for trace_id={trace_id}")
    return may_be_stored


def inject_pending_output(
    spans: List[Any],
    organization_id: Any,
    project_id: Any,
) -> int:
    """Inject parked mapped output into span attributes before storage.

    Called by the telemetry ingest endpoint *before*
    ``create_trace_spans()`` so an output that is already here is part
    of the span from the moment it is stored — no post-hoc UPDATE
    required. ``apply_pending_outputs`` is for one that comes later.

    Only injects into root spans (no parent) that already carry
    ``rhesis.conversation.input`` but lack ``rhesis.conversation.output``.

    Args:
        spans: Mutable list of OTELSpan / OTELSpanCreate objects
               whose ``attributes`` dict will be mutated in place.
        organization_id: The authenticated ingesting organization.
        project_id: The project the spans are being stored under.

    Returns:
        Number of spans that received an output injection.
    """
    found = _parked_outputs(spans, organization_id, project_id)
    for span, output in found:
        span.attributes[_OUTPUT_KEY] = output
        logger.debug(
            f"[CONVERSATION_IO] Injected output into span {span.span_id} (trace {span.trace_id})"
        )
    return len(found)


def apply_pending_outputs(
    db: Session,
    stored_spans: List[models.Trace],
    organization_id: Any,
    project_id: Any,
) -> int:
    """Write parked mapped output on stored root spans that still lack it.

    ``db`` is already bound to the tenant that the spans are stored under.
    Returns the number of spans updated. The caller commits.
    """
    found = _parked_outputs(stored_spans, organization_id, project_id)
    return sum(set_conversation_output(db, span.id, output) for span, output in found)


def link_pending_output(
    trace_id: str,
    organization_id: Any,
    project_id: Any,
    sent_at: float,
) -> None:
    """Write the output just parked on its turn's root span, if that is stored already.

    Only call it when ``register_pending_output`` says so: a caller may hold a database
    connection during the call, and this takes a second one. ``sent_at`` is the
    ``time.monotonic()`` of the call: a span stored before it is an earlier turn's.
    """
    scope = _scope(organization_id, project_id)
    if scope is None:
        return
    try:
        with get_db_with_tenant_variables(organization_id=scope[0], project_id=scope[1]) as db:
            roots = recent_root_spans(db, project_id, trace_id, time.monotonic() - sent_at)
            apply_pending_outputs(db, roots, *scope)
    except Exception:
        # The call succeeded; only its trace is missing the reply.
        logger.warning(f"Failed to link a parked output (trace={trace_id})", exc_info=True)


def _parked_outputs(
    spans: List[Any], organization_id: Any, project_id: Any
) -> List[Tuple[Any, str]]:
    """The turns' root spans that still lack their output, each with the one parked for it."""
    scope = _scope(organization_id, project_id)
    roots = [
        span
        for span in spans
        if not span.parent_span_id
        and span.status_code != StatusCode.ERROR  # a failed turn has no reply
        and _INPUT_KEY in span.attributes
        and _lacks_its_output(span)
    ]
    if scope is None or not roots:
        return []
    # Oldest first, as the parked turns are. timestamp() also takes a time without a zone.
    roots.sort(key=lambda root: root.end_time.timestamp())
    turns = _get_cache().turns_of(*scope, roots)
    return [
        (root, turn.output)
        for root, turn in zip(roots, turns, strict=True)
        if turn and turn.output and turn.output != root.attributes.get(_OUTPUT_KEY)
    ]


# ---------------------------------------------------------------
# 3. Input file linking (post-storage, when SDK spans arrive)
# ---------------------------------------------------------------


def register_pending_files(
    trace_id: str,
    files,
    organization_id: Any,
    project_id: Any,
) -> None:
    """Park FileReference metadata for deferred entity linking when SDK spans arrive.

    ``files`` can be a List[FileReference] (test-execution path) or a
    List[Dict] (legacy inline-base64 dicts from the playground path).
    Only metadata is serialised to the cache — no base64 bytes.
    """
    scope = _scope(organization_id, project_id)
    if scope is None:
        return
    try:
        from rhesis.sdk.connector.types import FileReference

        serialisable = [f.model_dump() if isinstance(f, FileReference) else f for f in files]
    except ImportError:
        serialisable = files

    files_json = json.dumps(serialisable)
    _get_cache().register_files(*scope, trace_id, files_json)
    logger.debug(f"[FILE_LINKING] Parked {len(files)} pending file(s) for trace_id={trace_id}")


def apply_pending_files(
    db: Session,
    stored_spans: List[models.Trace],
) -> int:
    """Link already-uploaded File rows to the stored Trace span.

    For FileReference entries (test-execution path): the File row already
    exists — this function only updates entity_id/entity_type to point at the
    Trace span.  No base64 decoding, no storage writes.

    For legacy inline-base64 dicts (playground path): creates a File row with
    storage upload (backward compat until the playground migrates to upload-first).

    ``db`` is already bound to the ingesting tenant; the cache scope comes
    from the stored trace rows. Returns the total number of files linked or created.
    """
    if not stored_spans:
        return 0

    cache = _get_cache()
    matched: Dict[Tuple[str, str, str], str] = {}
    for (organization_id, project_id), trace_ids in _trace_ids_by_scope(stored_spans).items():
        for tid, files_json in cache.pop_files_for_traces(
            organization_id, project_id, trace_ids
        ).items():
            matched[(organization_id, project_id, tid)] = files_json

    if not matched:
        return 0

    from rhesis.backend.app import schemas

    total = 0
    for span in stored_spans:
        # Only process files on the root span (no parent)
        if span.parent_span_id or span.organization_id is None or span.project_id is None:
            continue

        organization_id = str(span.organization_id)
        files_json = matched.get((organization_id, str(span.project_id), _arrived_under(span)))
        if files_json is None:
            continue

        files = json.loads(files_json)

        for idx, file_data in enumerate(files):
            if not isinstance(file_data, dict):
                continue

            # FileReference path (test-execution): file row already exists
            file_id = file_data.get("id")
            if file_id:
                try:
                    import uuid

                    from rhesis.backend.app.crud import file as file_crud

                    file_crud.link_file_to_entity(
                        db,
                        file_id=uuid.UUID(file_id),
                        entity_id=span.id,
                        entity_type="Trace",
                    )
                    total += 1
                    logger.debug(
                        f"[FILE_LINKING] Linked file_id={file_id} to "
                        f"trace_id={span.trace_id}, span_id={span.id}"
                    )
                except Exception as exc:
                    logger.warning(f"[FILE_LINKING] Failed to link file_id={file_id}: {exc}")
                continue

            # Legacy inline-base64 dict (playground path): create file row
            import base64 as _b64

            content_b64 = file_data.get("data")
            if not content_b64:
                continue

            try:
                content = _b64.b64decode(content_b64)
            except Exception:
                logger.warning(f"Failed to decode base64 for pending file {idx}")
                continue

            file_create = schemas.FileCreate(
                filename=file_data.get("filename", f"file_{idx}"),
                content_type=file_data.get("content_type", "application/octet-stream"),
                size_bytes=len(content),
                entity_id=span.id,
                entity_type="Trace",
                position=idx,
            )
            from rhesis.backend.app.crud import file as file_crud

            file_crud.create_file(db, file_create, organization_id=organization_id)
            total += 1

        logger.info(
            f"[FILE_LINKING] Processed {len(files)} file(s) for "
            f"trace_id={span.trace_id}, span_id={span.id}"
        )

    return total


# ---------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------


def _question(text: Any) -> str:
    """The question as its stored root span has it: without NULs and surrogates."""
    return clean_strings_recursive(str(text))[: ConversationContext.MAX_IO_LENGTH]


def _returned(root: Any) -> str:
    """What the function returned, as its root span recorded it."""
    return str(root.attributes.get(AIAttributes.FUNCTION_RESULT_PREVIEW, ""))


def _is_in(reply: str, returned: str) -> bool:
    """Whether what a root span recorded has this reply."""
    # Text is recorded as it is and the rest as JSON. Compare the start, as both are cut.
    start = json.dumps(reply)[:500]
    return bool(reply) and (start in returned or start in json.dumps(returned))


def _lacks_its_output(root: Any) -> bool:
    """Whether ``root`` has no output yet, or one that its function didn't return."""
    output, returned = root.attributes.get(_OUTPUT_KEY), _returned(root)
    return output is None or bool(returned and not _is_in(output, returned))


def _match(
    root: Any, turns: List[ParkedTurn], claim: Callable[[Any, ParkedTurn, List[ParkedTurn]], str]
) -> Optional[ParkedTurn]:
    """The turn that fits ``root`` best, among the free ones and the one that it has."""
    has = [turn for turn in turns if turn.root_span_id == root.span_id]
    if _OUTPUT_KEY in root.attributes and not has:
        return None  # the output didn't come from here
    free = [turn for turn in turns if turn.root_span_id is None and turn.fits(root)]
    # The one whose reply the function returned goes first, then the one it has, then the oldest.
    # An older turn's root span can get lost, and a turn can come after its root span.
    for turn in sorted(has + free, key=lambda turn: not turn.is_returned_by(root)):
        if turn in has:
            return turn
        turn.root_span_id = claim(root, turn, has)
        if turn.root_span_id == root.span_id:
            for other in has:
                other.root_span_id = None
            return turn
    return None


def _evict_stale(cache: dict) -> None:
    """Remove entries older than ``_CACHE_TTL`` (caller holds lock)."""
    cutoff = time.monotonic() - _CACHE_TTL
    stale_keys = [key for key, entry in cache.items() if entry.registered_at < cutoff]
    for key in stale_keys:
        del cache[key]
