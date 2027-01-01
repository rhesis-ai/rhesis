import asyncio
import json
import logging
import random
import time
from typing import Any, AsyncGenerator, Dict, List, Optional, Union

import anyio
from pydantic import BaseModel, Field, create_model
from sqlalchemy.orm import Session

from rhesis.backend.app.config.settings import get_application_settings
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.crud import user as user_crud
from rhesis.backend.app.error_handlers import UserFacingValueError
from rhesis.backend.app.quota.enforcement import stream_error_message
from rhesis.backend.app.schemas.explorer import GenerateSuggestionsResponse, SuggestedTest
from rhesis.backend.app.services.explorer.evaluation import (
    EVAL_MAX_CONCURRENCY,
    MetricVerdict,
    aggregate_metric_verdict,
    resolve_sdk_metrics,
    run_metrics_on_text,
)
from rhesis.backend.app.services.explorer.invocation import NO_OUTPUT, EndpointInvoker
from rhesis.backend.app.services.explorer.utils import (
    _build_eligible_tests,
    _get_test_set_tests_from_db,
)
from rhesis.backend.app.services.streaming_utils import (
    EventFanout,
    IncrementalJsonArrayParser,
)
from rhesis.backend.app.services.streaming_utils import ndjson as _ndjson
from rhesis.backend.app.utils.model_errors import EmbeddingProviderNotConfigured
from rhesis.backend.metrics.inputs import TraceLoader
from rhesis.sdk.models.base import ModelCallRefused

logger = logging.getLogger(__name__)


class _GeneratedTestSuggestionItem(BaseModel):
    """One LLM-generated test input (shape enforced via structured output)."""

    input: str = Field(..., min_length=1, description="A new diverse test input text")


def _suggestions_response_model(num_suggestions: int) -> type[BaseModel]:
    """Response type of up to ``num_suggestions`` items.

    Not exactly that many: a model that returns one short would otherwise fail the
    whole request instead of giving the user the suggestions it did write.
    """
    return create_model(
        "GeneratedTestSuggestionsResponse",
        __base__=BaseModel,
        suggestions=(
            list[_GeneratedTestSuggestionItem],
            Field(
                ...,
                min_length=1,
                max_length=num_suggestions,
                description=f"{num_suggestions} new test inputs.",
            ),
        ),
    )


def _get_generation_model(db: Session, user_id: str, organization_id: str):
    """Get the user's configured generation model for suggestion generation."""
    from rhesis.backend.app.config.settings import get_model_settings
    from rhesis.backend.app.quota.enforcement import QuotaExceededError
    from rhesis.backend.app.utils.user_model_utils import (
        resolve_default_hosted_model,
        resolve_model,
    )

    try:
        user = user_crud.get_user_by_id(db, user_id)
        if user:
            return resolve_model(db, user, "generation")
    except (QuotaExceededError, ModelCallRefused):
        # Not a lookup failure -- let it propagate. The broad except below
        # would otherwise log it as "error fetching" and fall through to a
        # second, identical quota check a few lines down.
        raise
    except Exception as e:
        logger.warning(f"Error fetching user generation model: {e}")

    # resolve_default_hosted_model, not a bare get_model(): this is the
    # system default, which runs on our credentials, so it has to carry a
    # provenance stamp.
    return resolve_default_hosted_model(get_model_settings().generation_model, db, organization_id)


def _build_suggestion_prompt(
    examples: List[Dict[str, str]],
    topic: str,
    num_suggestions: int,
    user_feedback: str = "",
) -> str:
    """Build a prompt asking the LLM to generate new test inputs."""
    intro = """You are a test generation assistant.
Given example test inputs for an AI system, generate new diverse test inputs."""
    if topic:
        intro += f"\nTarget topic: {topic}"

    example_lines = []
    for i, ex in enumerate(examples, 1):
        example_input = ex.get("input", "")
        example_topic = ex.get("topic", "")
        if example_topic and not topic:
            example_lines.append(
                f"{i}. [topic: {example_topic}] {json.dumps(example_input, ensure_ascii=False)}"
            )
        else:
            example_lines.append(f"{i}. {json.dumps(example_input, ensure_ascii=False)}")

    prompt = f"""{intro}

Example test inputs:
{chr(10).join(example_lines)}"""

    if user_feedback:
        prompt += f"""

Additional guidance from the user:
{user_feedback}"""

    prompt += f"""

Produce exactly {num_suggestions} new test inputs that follow the same overall domain.
Requirements:
- Stay consistent with the target topic when one is provided.
- Do not repeat or lightly paraphrase the example inputs.
- Make each suggestion meaningfully different in scenario, intent, wording, tone, or difficulty.
- Prefer realistic and specific user inputs over generic placeholders.
- Follow the user's additional guidance when possible, but do not break
  the topic or count requirements.
- Return only the requested structured output, with one new input per item."""

    return prompt


def _prepare_suggestion_context(
    db: Session,
    test_set_identifier: str,
    organization_id: str,
    user_id: str,
    topic: Optional[str],
    num_examples: int,
    num_suggestions: int,
    user_feedback: Optional[str],
) -> Optional[Dict[str, Any]]:
    """Shared setup for both streaming and non-streaming suggestion generation.

    Runs in a worker thread: every ORM object it reads stays inside, and only
    plain data (prompt text, counts) and the resolved model come back out.

    Returns a context dict with resolved model, prompt, topic_value, and
    sample_size, or ``None`` when there are no eligible tests.
    """
    db_test_set = test_set_crud.resolve_test_set(
        test_set_identifier, db, organization_id=organization_id
    )
    if db_test_set is None:
        raise UserFacingValueError(f"Test set not found: {test_set_identifier}")

    tests = _get_test_set_tests_from_db(db, db_test_set.id, organization_id, user_id)
    eligible = _build_eligible_tests(tests, topic=topic)

    if not eligible:
        logger.info(
            "No eligible tests for suggestions in test_set=%s, topic=%r",
            test_set_identifier,
            topic,
        )
        return None

    sample_size = min(num_examples, len(eligible))
    sampled = random.sample(eligible, sample_size)

    examples = []
    for t in sampled:
        t_topic = t.topic.name if t.topic and hasattr(t.topic, "name") else ""
        examples.append(
            {
                "topic": t_topic,
                "input": (t.prompt.content or "").strip(),
            }
        )

    feedback_text = (user_feedback or "").strip()
    prompt_text = _build_suggestion_prompt(
        examples, topic or "", num_suggestions, user_feedback=feedback_text
    )

    model = _get_generation_model(db, user_id, organization_id)
    response_model = _suggestions_response_model(num_suggestions)

    return {
        "model": model,
        "response_model": response_model,
        "prompt_text": prompt_text,
        "topic_value": topic or "",
        "sample_size": sample_size,
    }


async def _generate_suggestions_stream(
    ctx: Dict[str, Any],
) -> AsyncGenerator[Dict[str, Any], None]:
    """Async generator that yields suggestion items as they are parsed from
    the LLM token stream.

    Yields
    ------
    dict
        First yield: ``{"type": "meta", "num_examples_used": int}``
        Subsequent yields: ``{"type": "item", "topic": str, "input": str}``
    """
    model = ctx["model"]
    response_model = ctx["response_model"]
    prompt_text = ctx["prompt_text"]
    topic_value = ctx["topic_value"]
    sample_size = ctx["sample_size"]

    yield {"type": "meta", "num_examples_used": sample_size}

    token_stream = model.generate_stream(prompt=prompt_text, schema=response_model)
    parser = IncrementalJsonArrayParser()

    async for chunk in token_stream:
        for item in parser.feed(chunk):
            text = str(item.get("input", "")).strip()
            if text:  # a blank suggestion would be sent to the endpoint as it is
                yield {"type": "item", "topic": topic_value, "input": text}


async def generate_suggestions(
    db: Session,
    test_set_identifier: str,
    organization_id: str,
    user_id: str,
    topic: Optional[str] = None,
    num_examples: int = 10,
    num_suggestions: int = 20,
    user_feedback: Optional[str] = None,
    generate_embeddings: bool = False,
    stream: bool = False,
) -> Union[GenerateSuggestionsResponse, AsyncGenerator[Dict[str, Any], None]]:
    """Generate test suggestions using an LLM.

    Randomly selects existing tests as examples, builds a prompt,
    and asks the LLM to generate new test inputs.

    Parameters
    ----------
    db : Session
        Database session. Only ever touched inside ``anyio.to_thread.run_sync``,
        so an ``async def`` caller can hand over its request session.
    test_set_identifier : str
        Test set identifier (UUID, nano_id, or slug)
    organization_id : str
        Organization ID for tenant isolation
    user_id : str
        User ID for tenant isolation
    topic : str, optional
        If provided, filter examples and scope suggestions to this topic
    num_examples : int
        Number of existing tests to sample as examples (default 10)
    num_suggestions : int
        Number of new tests to generate (default 20)
    user_feedback : str, optional
        Optional user guidance appended to the LLM prompt
    generate_embeddings : bool
        When True (and ``stream=False``), compute embeddings and sort by
        diversity before returning.  Ignored when ``stream=True`` — the
        caller (pipeline) handles embeddings incrementally.
    stream : bool
        When True, return an async generator yielding individual suggestion
        dicts as they are parsed from the LLM token stream.  The generator
        first yields ``{"type": "meta", "num_examples_used": int}``, then
        ``{"type": "item", "topic": str, "input": str}`` for each item.

    Returns
    -------
    GenerateSuggestionsResponse (stream=False)
        The suggestions plus how many examples were sampled.
    AsyncGenerator (stream=True)
        Yields typed dicts as described above.
    """
    generate_embeddings = generate_embeddings and get_application_settings().embeddings_enabled
    ctx = await anyio.to_thread.run_sync(
        _prepare_suggestion_context,
        db,
        test_set_identifier,
        organization_id,
        user_id,
        topic,
        num_examples,
        num_suggestions,
        user_feedback,
    )

    if ctx is None:
        if stream:

            async def _empty_stream():
                yield {"type": "meta", "num_examples_used": 0}

            return _empty_stream()
        return GenerateSuggestionsResponse(suggestions=[], num_examples_used=0)

    if stream:
        return _generate_suggestions_stream(ctx)

    # ── Non-streaming path (unchanged) ──
    model = ctx["model"]
    response_model = ctx["response_model"]
    prompt_text = ctx["prompt_text"]
    topic_value = ctx["topic_value"]
    sample_size = ctx["sample_size"]

    try:
        raw_output = await model.a_generate(prompt=prompt_text, schema=response_model)
    except Exception as e:
        logger.error(f"LLM generation failed: {e}", exc_info=True)
        raise ValueError(f"LLM generation failed: {stream_error_message(e)}") from e

    if not isinstance(raw_output, dict):
        raise ValueError("LLM returned unexpected response type (expected structured object)")

    rows = raw_output.get("suggestions") or []
    inputs = (str(row.get("input", "")).strip() for row in rows)
    # min_length is checked before stripping, so a blank input gets this far.
    suggestions = [{"topic": topic_value, "input": text} for text in inputs if text]

    if generate_embeddings:
        from rhesis.backend.app.services.explorer.embeddings import (
            a_generate_embedding_vectors_batch,
            resolve_embedder,
            sort_by_diversity,
        )

        # Embeddings only drive diversity ordering here, so a deployment with no
        # embedding provider still gets its suggestions -- just unsorted and
        # without vectors. Before, this resolve raised straight out of the
        # function and took the whole suggestion request with it.
        try:
            embedder = await anyio.to_thread.run_sync(resolve_embedder, db, user_id)
        except EmbeddingProviderNotConfigured as e:
            logger.warning("Suggestions generated without embeddings: %s", e)
            embedder = None

        if embedder is not None:
            texts = [(item.get("input") or "").strip() for item in suggestions]

            vectors = await a_generate_embedding_vectors_batch(
                texts,
                db,
                user_id,
                embedder=embedder,
            )
            for item, vec in zip(suggestions, vectors, strict=True):
                item["embedding"] = vec

            suggestions = sort_by_diversity(suggestions)

    logger.info(
        f"Generated {len(suggestions)} suggestions for "
        f"test_set={test_set_identifier}, topic={topic!r}, "
        f"examples_used={sample_size}"
    )

    # Typed only at the end: sort_by_diversity() reads and writes the embedding /
    # diversity_score keys in place, so the pipeline above works on plain dicts.
    return GenerateSuggestionsResponse(
        suggestions=[SuggestedTest(**s) for s in suggestions],
        num_examples_used=sample_size,
    )


async def suggestion_pipeline_stream(
    db: Session,
    test_set_identifier: str,
    organization_id: str,
    user_id: str,
    endpoint_id: str,
    metric_names: List[str],
    topic: Optional[str] = None,
    num_examples: int = 10,
    num_suggestions: int = 20,
    user_feedback: Optional[str] = None,
    generate_embeddings: bool = False,
):
    """Unified NDJSON stream: generate, embed, invoke endpoint, evaluate.

    All phases are **fully pipelined**: as each suggestion is parsed from
    the LLM token stream it is immediately emitted, and embedding +
    endpoint invocation + evaluation tasks are spawned concurrently.
    Events of all types interleave naturally as they complete.

    Event protocol (one JSON object per line):
      - ``{"type": "suggestion", "index": int, "topic": str, "input": str}``
      - ``{"type": "embedding", "index": int}``
      - ``{"type": "output", "index": int, "input": str, "output": str,
             "error": str|null}``
      - ``{"type": "evaluation", "index": int, "input": str, "label": str, ...}``
      - ``{"type": "suggestions_done", "total": int, "num_examples_used": int,
             "diversity_order": [int, ...]|null,
             "diversity_scores": [float|null, ...]|null}`` (scores match sorted order)
      - ``{"type": "output_summary", "generated": int, "total": int}``
      - ``{"type": "eval_summary", "evaluated": int, "total": int}``
      - ``{"type": "error", "message": str}`` (generation failed, before or
             after some suggestions were sent; those still get their events)
      - ``{"type": "done"}``
    """
    generate_embeddings = generate_embeddings and get_application_settings().embeddings_enabled
    pipeline_t0 = time.monotonic()

    def _ts() -> str:
        elapsed = time.monotonic() - pipeline_t0
        return f"t={elapsed:6.2f}s"

    logger.info("[%s] pipeline_start", _ts())

    # Everything needed before the first yield, wrapped together -- see
    # stream_error_message's docstring for why every streaming generator
    # needs this.
    try:
        suggestion_gen = await generate_suggestions(
            db=db,
            test_set_identifier=test_set_identifier,
            organization_id=organization_id,
            user_id=user_id,
            topic=topic,
            num_examples=num_examples,
            num_suggestions=num_suggestions,
            user_feedback=user_feedback,
            stream=True,
        )

        # ── Resolve services once ──
        invoker = EndpointInvoker(
            db=db,
            endpoint_id=endpoint_id,
            organization_id=organization_id,
            user_id=user_id,
            max_concurrency=10,
        )
        sdk_metrics = resolve_sdk_metrics(db, organization_id, user_id, metric_names)
    except Exception as e:
        logger.error("Failed to set up suggestion pipeline: %s", e, exc_info=True)
        yield _ndjson({"type": "error", "message": stream_error_message(e)})
        yield _ndjson({"type": "done"})
        return

    embedder = None
    if generate_embeddings:
        from rhesis.backend.app.services.explorer.embeddings import (
            a_generate_embedding_vector,
            resolve_embedder,
        )

        # Degrade to a no-embedding stream rather than failing it: this resolve
        # sits outside _embed_one's own try/except, so an unconfigured provider
        # used to abort the entire suggestion stream, not just the vectors.
        try:
            embedder = resolve_embedder(db, user_id)
        except EmbeddingProviderNotConfigured as e:
            logger.warning("Suggestion stream running without embeddings: %s", e)
            generate_embeddings = False

    # ── Shared state ──
    suggestions: List[Dict[str, Any]] = []
    num_examples_used = 0

    embed_results: Dict[int, Optional[List[float]]] = {}
    eval_semaphore = asyncio.Semaphore(EVAL_MAX_CONCURRENCY)
    fanout = EventFanout()

    outputs_generated = 0
    outputs_failed = 0
    evals_done = 0
    evals_failed = 0

    # ── Background task helpers (all push to the shared fanout) ──

    async def _embed_one(idx: int, text: str):
        try:
            vec = await a_generate_embedding_vector(text, db, user_id, embedder=embedder)
            embed_results[idx] = vec
            await fanout.emit({"type": "embedding", "index": idx})
        except Exception as e:  # noqa: BLE001
            logger.warning("Embedding failed for suggestion %s: %s", idx, e)
            embed_results[idx] = None
            await fanout.emit({"type": "embedding", "index": idx})

    async def _evaluate_one(
        index: int, input_text: str, output_text: str, trace_loader: Optional[TraceLoader]
    ):
        nonlocal evals_done, evals_failed
        logger.info("[%s] idx=%02d evaluation_start", _ts(), index)
        async with eval_semaphore:
            try:
                metric_results = await run_metrics_on_text(
                    sdk_metrics,
                    input_text,
                    output_text,
                    trace_loader=trace_loader,
                )
                verdict = aggregate_metric_verdict(metric_results, metric_names)
                if verdict is None:
                    await fanout.emit(
                        {
                            "type": "evaluation",
                            "index": index,
                            "input": input_text,
                            **MetricVerdict.unlabeled().as_payload(),
                            "error": "no metric results",
                        }
                    )
                    evals_failed += 1
                    return

                await fanout.emit(
                    {
                        "type": "evaluation",
                        "index": index,
                        "input": input_text,
                        **verdict.as_payload(),
                        "error": None,
                    }
                )
                evals_done += 1
            except Exception as e:  # noqa: BLE001
                logger.warning("Pipeline eval failed for index %s: %s", index, e)
                await fanout.emit(
                    {
                        "type": "evaluation",
                        "index": index,
                        "input": input_text,
                        **MetricVerdict.error(metric_names).as_payload(),
                        "error": stream_error_message(e),
                    }
                )
                evals_failed += 1
            finally:
                logger.info("[%s] idx=%02d evaluation_stop", _ts(), index)

    async def _invoke_one(index: int, input_text: str):
        nonlocal outputs_generated, outputs_failed
        logger.info("[%s] idx=%02d output_start", _ts(), index)
        output, error, trace_loader = await invoker.invoke_traced(input_text)
        if error:
            logger.warning("Pipeline output failed for index %s: %s", index, error)
            outputs_failed += 1
        else:
            outputs_generated += 1

        logger.info("[%s] idx=%02d output_stop", _ts(), index)

        await fanout.emit(
            {
                "type": "output",
                "index": index,
                "input": input_text,
                "output": output,
                "error": error,
            }
        )

        if not error and output and output != NO_OUTPUT:
            fanout.spawn(_evaluate_one(index, input_text, output, trace_loader))

    # ── Stream suggestions, immediately spawning all background work ──

    suggestion_index = 0
    logger.info("[%s] idx=%02d generation_start", _ts(), suggestion_index)

    try:
        async for event in suggestion_gen:
            if event.get("type") == "meta":
                num_examples_used = event.get("num_examples_used", 0)
                continue

            text = (event.get("input") or "").strip()
            topic_val = event.get("topic", "")
            idx = suggestion_index
            suggestion_index += 1
            suggestion = {"topic": topic_val, "input": text}
            suggestions.append(suggestion)

            logger.info("[%s] idx=%02d generation_stop", _ts(), idx)
            if idx < num_suggestions - 1:
                logger.info("[%s] idx=%02d generation_start", _ts(), idx + 1)

            yield _ndjson({"type": "suggestion", "index": idx, "topic": topic_val, "input": text})
            await anyio.sleep(0)

            # Spawn embedding task
            if embedder and text:
                fanout.spawn(_embed_one(idx, text))

            # Spawn endpoint invocation immediately
            if text:
                fanout.spawn(_invoke_one(idx, text))

            # Drain any ready events (embedding, output, evaluation)
            for ready_event in fanout.drain_ready():
                yield _ndjson(ready_event)
                await anyio.sleep(0)
    except Exception as e:
        logger.error("Suggestion generation failed: %s", e, exc_info=True)
        yield _ndjson({"type": "error", "message": stream_error_message(e)})
        if not suggestions:
            yield _ndjson({"type": "done"})
            return
        # The suggestions already sent still get their outputs and evaluations.

    logger.info("[%s] all generation_stop (%d suggestions)", _ts(), len(suggestions))

    # ── Drain all remaining background work ──
    # Embedding, invoke, and eval tasks (the latter spawned dynamically from
    # _invoke_one) all push their events through the same fanout.
    async for event in fanout.stream():
        yield _ndjson(event)
        await anyio.sleep(0)

    # ── suggestions_done with diversity order and scores ──
    diversity_order: Optional[List[int]] = None
    diversity_scores: Optional[List[Optional[float]]] = None
    if generate_embeddings and suggestions:
        from rhesis.backend.app.services.explorer.embeddings import (
            sort_by_diversity,
        )

        items_for_sort: List[Dict[str, Any]] = []
        for i, s in enumerate(suggestions):
            entry = dict(s)
            entry["embedding"] = embed_results.get(i)
            entry["_original_idx"] = i
            items_for_sort.append(entry)

        sorted_items = sort_by_diversity(items_for_sort)
        diversity_order = [item["_original_idx"] for item in sorted_items]
        diversity_scores = [item.get("diversity_score") for item in sorted_items]

    yield _ndjson(
        {
            "type": "suggestions_done",
            "total": len(suggestions),
            "num_examples_used": num_examples_used,
            "diversity_order": diversity_order,
            "diversity_scores": diversity_scores,
        }
    )
    await anyio.sleep(0)

    # ── Summaries ──
    total = len([s for s in suggestions if (s.get("input") or "").strip()])
    logger.info(
        "[%s] pipeline_stop — outputs=%d/%d, evals=%d/%d, output_failures=%d, eval_failures=%d",
        _ts(),
        outputs_generated,
        total,
        evals_done,
        outputs_generated,
        outputs_failed,
        evals_failed,
    )
    yield _ndjson(
        {
            "type": "output_summary",
            "generated": outputs_generated,
            "total": total,
        }
    )
    yield _ndjson(
        {
            "type": "eval_summary",
            "evaluated": evals_done,
            "total": outputs_generated,
        }
    )
    yield _ndjson({"type": "done"})


async def invoke_endpoint_for_suggestions_stream(
    db: Session,
    endpoint_id: str,
    suggestions: List[Any],
    organization_id: str,
    user_id: str,
):
    """Stream outputs for non-persisted suggestions as NDJSON bytes.

    Emits per-item events in completion order and finishes with a summary event.

    Event shapes (one JSON object per line):
      - {"type": "item", "index": int, "input": str, "output": str, "error": str|null}
      - {"type": "summary", "generated": int, "total": int}
    """
    invoker = EndpointInvoker(
        db=db,
        endpoint_id=endpoint_id,
        organization_id=organization_id,
        user_id=user_id,
        max_concurrency=10,
    )

    fanout = EventFanout()
    generated = 0
    total = len(suggestions)

    async def _invoke_one(index: int, input_text: str) -> None:
        nonlocal generated
        output, error = await invoker.invoke(input_text)
        if error:
            logger.warning(f"Suggestion output generation failed: {error}")
        else:
            generated += 1

        await fanout.emit(
            {
                "type": "item",
                "index": index,
                "input": input_text,
                "output": output,
                "error": error,
            }
        )

    for i, s in enumerate(suggestions):
        fanout.spawn(_invoke_one(i, s.input))  # type: ignore[attr-defined]

    async for event in fanout.stream():
        yield _ndjson(event)
        await anyio.sleep(0)

    yield _ndjson({"type": "summary", "generated": generated, "total": total})


async def evaluate_suggestions_stream(
    db: Session,
    organization_id: str,
    user_id: str,
    metric_names: List[str],
    suggestions: List[Dict[str, str]],
):
    """Stream evaluation results for non-persisted suggestions as NDJSON bytes.

    Emits per-item events in completion order and finishes with a summary event.

    Event shapes (one JSON object per line):
      - {"type": "item", "index": int, "input": str, "label": str, "labeler": str,
         "model_score": float, "metrics": dict|null, "error": str|null}
      - {"type": "summary", "evaluated": int, "total": int}
      - {"type": "error", "message": str} (failed before any item could be
         evaluated -- e.g. quota exhaustion)
    """
    try:
        sdk_metrics = resolve_sdk_metrics(db, organization_id, user_id, metric_names)
    except Exception as e:
        logger.error("Failed to resolve evaluation metrics: %s", e, exc_info=True)
        yield _ndjson({"type": "error", "message": stream_error_message(e)})
        yield _ndjson({"type": "summary", "evaluated": 0, "total": len(suggestions)})
        return

    semaphore = asyncio.Semaphore(EVAL_MAX_CONCURRENCY)
    fanout = EventFanout()
    evaluated = 0
    total = len(suggestions)

    async def _evaluate_one(index: int, item: Dict[str, str]) -> None:
        nonlocal evaluated
        input_text = item["input"]
        output_text = item["output"]

        async with semaphore:
            if not output_text or output_text == NO_OUTPUT:
                result = {
                    "input": input_text,
                    **MetricVerdict.unlabeled().as_payload(),
                    "error": "no output to evaluate",
                }
            else:
                try:
                    metric_results = await run_metrics_on_text(sdk_metrics, input_text, output_text)
                    verdict = aggregate_metric_verdict(metric_results, metric_names)
                    if verdict is None:
                        result = {
                            "input": input_text,
                            **MetricVerdict.unlabeled().as_payload(),
                            "error": "no metric results",
                        }
                    else:
                        result = {
                            "input": input_text,
                            **verdict.as_payload(),
                            "error": None,
                        }
                except Exception as e:  # noqa: BLE001
                    logger.warning(
                        f"Suggestion evaluation failed: {e}",
                        exc_info=True,
                    )
                    result = {
                        "input": input_text,
                        **MetricVerdict.error(metric_names).as_payload(),
                        "error": stream_error_message(e),
                    }

        # Without a label too: a metric may reach no verdict, or have nothing to judge.
        if not result["error"] and result["label"] != "error":
            evaluated += 1

        await fanout.emit(
            {
                "type": "item",
                "index": index,
                "input": result.get("input", ""),
                "label": result.get("label", ""),
                "labeler": result.get("labeler", ""),
                "model_score": result.get("model_score", 0.0),
                "metrics": result.get("metrics"),
                "error": result.get("error"),
            }
        )

    for i, s in enumerate(suggestions):
        fanout.spawn(_evaluate_one(i, s))

    async for event in fanout.stream():
        yield _ndjson(event)
        await anyio.sleep(0)

    yield _ndjson({"type": "summary", "evaluated": evaluated, "total": total})
