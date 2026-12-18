"""Suggested tests for an Explorer session, as one NDJSON stream.

The shared generator writes whole tests (``TestSpec``) like the session's own, and each one
is played once in place, as Try does, so the person sees how the endpoint answers before
accepting it. Nothing is stored until a suggestion is accepted.
"""

import asyncio
import logging
import random
from dataclasses import dataclass, field
from typing import Any, AsyncGenerator, Dict, List, Optional

import anyio
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.config.settings import get_application_settings
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.models.topic import TOPIC_SEPARATOR
from rhesis.backend.app.quota.enforcement import stream_error_message
from rhesis.backend.app.schemas.explorer_metadata import parse_explorer_test_metadata
from rhesis.backend.app.services.explorer.utils import _get_test_set_tests_from_db
from rhesis.backend.app.services.streaming_utils import EventFanout
from rhesis.backend.app.services.streaming_utils import ndjson as _ndjson
from rhesis.backend.app.services.test_spec import SPEC_FIELDS, stored_spec
from rhesis.backend.app.utils.model_errors import EmbeddingProviderNotConfigured
from rhesis.sdk.spec import TestSpec
from rhesis.sdk.synthesizers.config_synthesizer import GenerationConfig
from rhesis.sdk.synthesizers.content import Content

logger = logging.getLogger(__name__)

#: How many suggestions play against the endpoint at once.
PLAY_MAX_CONCURRENCY = 5

_DEFAULT_PROMPT = "New tests for the same AI system, in the same domain as the examples."


@dataclass
class SuggestionContext:
    """What the stream needs from the database, read once in a worker thread."""

    test_set_id: str
    project_id: str
    topic: str
    examples: List[str]
    content: Content


@dataclass
class _Counts:
    played: int = 0
    judged: int = 0
    specs: List[Dict[str, Any]] = field(default_factory=list)
    embeddings: Dict[int, Optional[List[float]]] = field(default_factory=dict)


def _under(topic_path: str, topic: Optional[str]) -> bool:
    return not topic or topic_path == topic or topic_path.startswith(topic + TOPIC_SEPARATOR)


def content_of(specs: List[TestSpec]) -> Content:
    """What to generate, following the examples: questions, conversations, or both."""
    simulated = {spec.simulation is not None for spec in specs}
    if simulated == {True}:
        return Content.CONVERSATIONS
    if simulated == {False}:
        return Content.QUESTIONS
    return Content.BOTH


def prepare_suggestion_context(
    db: Session,
    test_set_identifier: str,
    organization_id: str,
    user_id: str,
    topic: Optional[str],
    num_examples: int,
) -> Optional[SuggestionContext]:
    """Sample the session's tests under ``topic`` as examples. None when it has none.

    Runs in a worker thread: every ORM object stays inside, only plain data comes out.
    """
    db_test_set = test_set_crud.resolve_test_set(
        test_set_identifier, db, organization_id=organization_id
    )
    if db_test_set is None:
        raise ValueError(f"Test set not found: {test_set_identifier}")

    tests = [
        test
        for test in _get_test_set_tests_from_db(db, db_test_set.id, organization_id, user_id)
        if not parse_explorer_test_metadata(test.test_metadata).is_topic_marker
        and _under(getattr(test.topic, "name", "") or "", topic)
    ]
    if not tests:
        return None
    specs = [stored_spec(test) for test in random.sample(tests, min(num_examples, len(tests)))]
    return SuggestionContext(
        test_set_id=str(db_test_set.id),
        project_id=str(db_test_set.project_id) if db_test_set.project_id else "",
        topic=topic or "",
        examples=[spec.summary() for spec in specs],
        content=content_of(specs),
    )


def generation_config(ctx: SuggestionContext, user_feedback: Optional[str]) -> GenerationConfig:
    """Ask for new tests like the examples, on the session's topic."""
    examples = "\n\n".join(f"Example {i}:\n{text}" for i, text in enumerate(ctx.examples, 1))
    return GenerationConfig(
        generation_prompt=(user_feedback or "").strip() or _DEFAULT_PROMPT,
        topics=[ctx.topic] if ctx.topic else None,
        additional_context=(
            f"Existing tests of this system:\n\n{examples}\n\n"
            "Write new tests like these, not paraphrases of them."
        ),
    )


def suggestion_of(item: Dict[str, Any], topic: str) -> Dict[str, Any]:
    """A generated test as a suggestion: its spec, on the session's topic when one is set.

    The generator's requirement and category are dropped: Explorer tests carry neither.
    """
    return {
        "topic": topic or item.get("topic") or "",
        "spec": {key: item[key] for key in SPEC_FIELDS if item.get(key) is not None},
    }


def play_event(index: int, played: Dict[str, Any]) -> Dict[str, Any]:
    """An in-place play's result as the stream's ``play`` event."""
    output = played.get("test_output")
    failed = (output or {}).get("error") or {}
    return {
        "type": "play",
        "index": index,
        "output": output,
        "status": played.get("status"),
        "metrics": (played.get("test_metrics") or {}).get("metrics") or {},
        "error": played.get("error") or failed.get("message"),
    }


def _diversity(counts: _Counts) -> Dict[str, Any]:
    from rhesis.backend.app.services.explorer.embeddings import sort_by_diversity

    items = [
        {"embedding": counts.embeddings.get(i), "_original_idx": i}
        for i in range(len(counts.specs))
    ]
    ordered = sort_by_diversity(items)
    return {
        "diversity_order": [item["_original_idx"] for item in ordered],
        "diversity_scores": [item.get("diversity_score") for item in ordered],
    }


def _resolve_embedder(db: Session, user_id: str, wanted: bool):
    if not (wanted and get_application_settings().embeddings_enabled):
        return None
    from rhesis.backend.app.services.explorer.embeddings import resolve_embedder

    # Degrade to a stream without diversity order rather than failing it.
    try:
        return resolve_embedder(db, user_id)
    except EmbeddingProviderNotConfigured as e:
        logger.warning("Suggestion stream running without embeddings: %s", e)
        return None


async def _start(
    db: Session,
    user: models.User,
    test_set_identifier: str,
    topic: Optional[str],
    num_examples: int,
    num_suggestions: int,
    user_feedback: Optional[str],
):
    """The context and the generator's stream, or (None, None) when there are no examples."""
    from rhesis.backend.app.services.generation import generate_tests_stream

    ctx = await anyio.to_thread.run_sync(
        prepare_suggestion_context,
        db,
        test_set_identifier,
        str(user.organization_id),
        str(user.id),
        topic,
        num_examples,
    )
    if ctx is None:
        return None, None
    stream = generate_tests_stream(
        db,
        user,
        generation_config(ctx, user_feedback),
        num_tests=num_suggestions,
        content=ctx.content,
        project_id=ctx.project_id or None,
    )
    return ctx, stream


async def suggestion_pipeline_stream(
    db: Session,
    user: models.User,
    test_set_identifier: str,
    endpoint_id: str,
    topic: Optional[str] = None,
    num_examples: int = 10,
    num_suggestions: int = 20,
    user_feedback: Optional[str] = None,
    generate_embeddings: bool = False,
) -> AsyncGenerator[bytes, None]:
    """Generate suggestions like the session's tests, and play each one once, as NDJSON.

    Events (one JSON object per line), interleaved as work completes:
      - ``{"type": "suggestion", "index", "topic", "spec"}``
      - ``{"type": "embedding", "index"}``
      - ``{"type": "play", "index", "output", "status", "metrics", "error"}``: the
        play's ``TestOutput``, its status and its metric entries, judged with the
        session's metrics as a run would
      - ``{"type": "suggestions_done", "total", "num_examples_used", "diversity_order",
        "diversity_scores"}``
      - ``{"type": "summary", "played", "judged", "total"}``
      - ``{"type": "error", "message"}``, a failure before any suggestion
      - ``{"type": "done"}``
    """
    try:
        ctx, generated = await _start(
            db, user, test_set_identifier, topic, num_examples, num_suggestions, user_feedback
        )
        embedder = _resolve_embedder(db, str(user.id), generate_embeddings) if ctx else None
    except Exception as e:
        logger.error("Failed to set up suggestion pipeline: %s", e, exc_info=True)
        yield _ndjson({"type": "error", "message": stream_error_message(e)})
        yield _ndjson({"type": "done"})
        return

    counts = _Counts()
    if ctx is not None:
        pipeline = _Pipeline(db, user, endpoint_id, ctx, embedder, counts)
        async for chunk in pipeline.run(generated):
            yield chunk

    diversity = _diversity(counts) if embedder and counts.specs else {}
    yield _ndjson(
        {
            "type": "suggestions_done",
            "total": len(counts.specs),
            "num_examples_used": len(ctx.examples) if ctx else 0,
            "diversity_order": diversity.get("diversity_order"),
            "diversity_scores": diversity.get("diversity_scores"),
        }
    )
    yield _ndjson(
        {
            "type": "summary",
            "played": counts.played,
            "judged": counts.judged,
            "total": len(counts.specs),
        }
    )
    yield _ndjson({"type": "done"})


class _Pipeline:
    """Streams generated suggestions and fans out their embedding and play."""

    def __init__(self, db, user, endpoint_id, ctx, embedder, counts: _Counts):
        self.db = db
        self.user = user
        self.endpoint_id = endpoint_id
        self.ctx = ctx
        self.embedder = embedder
        self.counts = counts
        self.fanout = EventFanout()
        self.plays = asyncio.Semaphore(PLAY_MAX_CONCURRENCY)

    async def run(self, generated) -> AsyncGenerator[bytes, None]:
        try:
            async for item in generated:
                for chunk in self._suggest(item):
                    yield chunk
                    await anyio.sleep(0)
        except Exception as e:
            # The suggestions so far still play; the stream says why it stopped short.
            logger.error("Suggestion generation failed: %s", e, exc_info=True)
            yield _ndjson({"type": "error", "message": stream_error_message(e)})
        async for event in self.fanout.stream():
            yield _ndjson(event)
            await anyio.sleep(0)

    def _suggest(self, item: Dict[str, Any]) -> List[bytes]:
        suggestion = suggestion_of(item, self.ctx.topic)
        index = len(self.counts.specs)
        self.counts.specs.append(suggestion["spec"])
        if self.embedder is not None:
            self.fanout.spawn(self._embed(index, suggestion["spec"]))
        self.fanout.spawn(self._play(index, suggestion))
        ready = [_ndjson(event) for event in self.fanout.drain_ready()]
        return [_ndjson({"type": "suggestion", "index": index, **suggestion}), *ready]

    async def _embed(self, index: int, spec: Dict[str, Any]) -> None:
        from rhesis.backend.app.services.explorer.embeddings import a_generate_embedding_vector

        try:
            text = TestSpec.model_validate(spec).summary()
            self.counts.embeddings[index] = await a_generate_embedding_vector(
                text, self.db, str(self.user.id), embedder=self.embedder
            )
        except Exception as e:  # noqa: BLE001
            logger.warning("Embedding failed for suggestion %s: %s", index, e)
            self.counts.embeddings[index] = None
        await self.fanout.emit({"type": "embedding", "index": index})

    async def _play(self, index: int, suggestion: Dict[str, Any]) -> None:
        from rhesis.backend.app.services.test_execution import play_in_own_session

        async with self.plays:
            try:
                played = await play_in_own_session(
                    {**suggestion["spec"], "topic": suggestion["topic"] or None},
                    self.endpoint_id,
                    str(self.user.organization_id),
                    str(self.user.id),
                    test_set_id=self.ctx.test_set_id,
                    project_id=self.ctx.project_id,
                )
            except Exception as e:  # noqa: BLE001
                logger.warning("Suggestion %s failed to play: %s", index, e)
                played = {"error": str(e) or type(e).__name__}
        event = play_event(index, played)
        self.counts.played += event["error"] is None
        self.counts.judged += bool(event["metrics"])
        await self.fanout.emit(event)
