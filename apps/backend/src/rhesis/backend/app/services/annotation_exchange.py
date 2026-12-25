"""The exchange an annotation judged: what went in and what came back, with the ones before it.

Best effort, in a few batched reads. A test result reads its exchanges through one of them:
the reply a reply annotation names, the first one a metric's judge pointed at, or else its
first sent message; or every exchange, for a metric that judges the whole test. A result with
no messages reads its test's first sent message and the stored output. A trace reads the
conversation attributes on the annotated span, or on the first root span of its trace that
carries them, falling back to the endpoint's result for the reply. A test reads its first
sent message; it has no reply of its own.
"""

import json
import uuid
from typing import Any, Dict, List, Optional, Sequence, Tuple

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import AnnotationTarget, EntityType
from rhesis.backend.app.crud.telemetry import get_root_spans_for_traces, get_spans_by_ids
from rhesis.backend.app.crud.test import get_tests_by_id
from rhesis.backend.app.crud.test_result import get_test_results_with_tests
from rhesis.backend.app.services.annotation_override.common import (
    find_metric_key,
    parse_turn_number,
)
from rhesis.backend.app.services.metric_results import entries_by_test_result
from rhesis.backend.app.services.test_output import stored_output
from rhesis.backend.app.services.test_spec import first_exchange, result_exchange

CONVERSATION_INPUT = "rhesis.conversation.input"
CONVERSATION_OUTPUT = "rhesis.conversation.output"
# What an endpoint returned, recorded by the SDK on the turn's root span.
FUNCTION_RESULT = "function.result"

Exchange = Tuple[Optional[str], Optional[str]]
Conversation = List[Exchange]


def _text(value: Any) -> Optional[str]:
    if isinstance(value, str) and value.strip():
        return value
    return None


def output_text(test_output: Any) -> Optional[str]:
    """What the system under test last answered, out of a stored output."""
    output = stored_output(test_output)
    return _text(output.last_reply) if output is not None else None


def _ids_of(annotations: Sequence[models.Annotation], entity_type: EntityType) -> list:
    return list({a.entity_id for a in annotations if a.entity_type == entity_type.value})


def annotated_turn(annotation: models.Annotation, metrics: Any) -> Optional[int]:
    """The 1-based reply a conversation's annotation is about, or None for the whole one.

    A metric annotation takes the first reply that metric's judge based its verdict on;
    ``metrics`` is the result's stored metrics dict (``entries_by_test_result``).
    """
    reference = annotation.target_reference or ""
    if annotation.target_type == AnnotationTarget.REPLY.value:
        return parse_turn_number(reference)
    if annotation.target_type != AnnotationTarget.METRIC.value:
        return None
    if not isinstance(metrics, dict):
        return None
    key = find_metric_key(metrics, reference)
    turns = (metrics.get(key) or {}).get("relevant_turns") if key else None
    numbers = [t for t in turns or [] if isinstance(t, int)]
    return min(numbers) if numbers else None


def _conversation(test_output: Any, turn: Optional[int], whole: bool) -> Optional[Conversation]:
    """A result's exchanges, through the one named by its 1-based number (the first sent one
    when unnamed), or every exchange when ``whole``. A lone reply is a conversation of one
    exchange. None when nothing ran."""
    output = stored_output(test_output)
    if output is None or not output.messages:
        return None
    users = output.user_messages
    if not whole:
        places = {m.place for m in users}
        sent = [m.place for m in users if m.sent] or sorted(places)
        last = turn - 1 if turn is not None and turn - 1 in places else sent[0]
        users = [m for m in users if m.place <= last]
    exchanges = []
    for user in users:
        reply = output.reply_to(user.place)
        exchanges.append((_text(user.content), _text(reply.content) if reply else None))
    return exchanges


def _test_result_conversations(
    db: Session, annotations: Sequence[models.Annotation], whole: bool
) -> Dict[uuid.UUID, Conversation]:
    """``{annotation_id: conversation}``: two annotations on one result can name different
    turns."""
    results = get_test_results_with_tests(db, _ids_of(annotations, EntityType.TEST_RESULT))
    stored = entries_by_test_result(db, list(results))
    conversations = {}
    for annotation in annotations:
        result = results.get(annotation.entity_id)
        if result is None:
            continue
        metrics = stored.get(result.id, {})
        turns = _conversation(result.test_output, annotated_turn(annotation, metrics), whole)
        if turns:
            conversations[annotation.id] = turns
            continue
        ask = result_exchange(result)[0]
        conversations[annotation.id] = [(_text(ask), output_text(result.test_output))]
    return conversations


def _function_result(value: Any) -> Optional[str]:
    """The reply inside an endpoint's recorded result, which may be JSON text."""
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return _text(value)
    if isinstance(value, dict):
        return next((_text(value[k]) for k in ("response", "output") if _text(value.get(k))), None)
    return _text(value)


def _span_io(span: models.Trace) -> Exchange:
    attributes = span.attributes or {}
    output = _text(attributes.get(CONVERSATION_OUTPUT)) or _function_result(
        attributes.get(FUNCTION_RESULT)
    )
    return _text(attributes.get(CONVERSATION_INPUT)), output


def _trace_exchanges(db: Session, ids: list) -> Dict[uuid.UUID, Exchange]:
    spans = get_spans_by_ids(db, ids)
    roots: Dict[str, Exchange] = {}
    for root in get_root_spans_for_traces(db, list({s.trace_id for s in spans.values()})):
        io = _span_io(root)
        if root.trace_id not in roots and (io[0] or io[1]):
            roots[root.trace_id] = io
    exchanges = {}
    for span_id, span in spans.items():
        io = _span_io(span)
        exchanges[span_id] = io if (io[0] or io[1]) else roots.get(span.trace_id, (None, None))
    return exchanges


def _test_exchanges(db: Session, ids: list) -> Dict[uuid.UUID, Exchange]:
    exchanges = {}
    for test_id, test in get_tests_by_id(db, ids).items():
        exchanges[test_id] = (_text(first_exchange(test.messages, test.expect_data)[0]), None)
    return exchanges


def conversations_for(
    db: Session, annotations: Sequence[models.Annotation], whole: bool = False
) -> Dict[uuid.UUID, Conversation]:
    """``{annotation_id: [(input, output), ...]}``, ending with the exchange the annotation
    judged; every exchange of a conversation when ``whole``. A trace or a test is one exchange,
    ``(None, None)`` when nothing can be found."""
    by_entity: Dict[uuid.UUID, Exchange] = {}
    by_entity.update(_trace_exchanges(db, _ids_of(annotations, EntityType.TRACE)))
    by_entity.update(_test_exchanges(db, _ids_of(annotations, EntityType.TEST)))
    by_annotation = _test_result_conversations(db, annotations, whole)
    return {
        a.id: by_annotation.get(a.id) or [by_entity.get(a.entity_id, (None, None))]
        for a in annotations
    }


def exchanges_for(
    db: Session, annotations: Sequence[models.Annotation]
) -> Dict[uuid.UUID, Exchange]:
    """``{annotation_id: (input, output)}``; ``(None, None)`` when nothing can be found."""
    return {key: turns[-1] for key, turns in conversations_for(db, annotations).items()}
