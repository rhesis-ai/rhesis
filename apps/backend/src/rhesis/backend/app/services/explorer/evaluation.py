import asyncio
import dataclasses
import json
import logging
from dataclasses import dataclass, field
from typing import Any, Callable, Dict, List, Optional, Tuple
from uuid import UUID

import anyio
from sqlalchemy.orm import Session

from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.crud.annotation import get_annotations_for_tests
from rhesis.backend.app.crud.explorer import set_explorer_test_metadata
from rhesis.backend.app.crud.metric import get_metrics
from rhesis.backend.app.error_handlers import UserFacingValueError
from rhesis.backend.app.quota.enforcement import stream_error_message
from rhesis.backend.app.schemas.explorer import (
    EvaluateFailedItem,
    EvaluateResponse,
    EvaluateResultItem,
)
from rhesis.backend.app.schemas.explorer_metadata import (
    ExplorerMetricEvalDetail,
    ExplorerTestMetadata,
    parse_explorer_test_metadata,
)
from rhesis.backend.app.services.explorer.invocation import NO_OUTPUT
from rhesis.backend.app.services.explorer.labels import entity_level, label_of
from rhesis.backend.app.services.explorer.utils import (
    _build_eligible_tests,
    _get_test_set_tests_from_db,
)
from rhesis.backend.app.utils.user_model_utils import resolve_model, text_model_for
from rhesis.backend.metrics.metric_config import metric_model_to_config
from rhesis.backend.metrics.strategies.local import create_metric
from rhesis.sdk.metrics import MetricConfig
from rhesis.sdk.metrics.targets import reported_error

logger = logging.getLogger(__name__)

EVAL_MAX_CONCURRENCY = 20


def _serialize_details_for_api(details: Dict[str, Any]) -> Dict[str, Any]:
    """Make metric ``details`` JSON-serializable for API/DB storage."""
    if not details:
        return {}
    try:
        return json.loads(json.dumps(details, default=str))
    except (TypeError, ValueError):
        return {}


def build_metrics_summary_for_response(
    valid: Dict[str, Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    """Build per-metric payload for HTTP responses and ``test_metadata.metrics``."""
    out: Dict[str, Dict[str, Any]] = {}
    for name, v in valid.items():
        detail = ExplorerMetricEvalDetail(
            score=v.get("score") or 0.0,
            is_successful=v.get("is_successful"),
            not_applicable=v.get("not_applicable") or None,
            reason=v.get("reason"),
            details=v.get("details") or None,
        )
        out[name] = detail.model_dump(mode="json", exclude_none=True)
    return out


@dataclass(frozen=True)
class MetricVerdict:
    """Aggregated outcome of running several metrics on one (input, output) pair."""

    label: str
    labeler: str
    model_score: float
    metrics: Optional[Dict[str, Dict[str, Any]]] = None
    # Raw valid per-metric results, kept for callers that need a per-metric breakdown.
    per_metric: Dict[str, Dict[str, Any]] = field(default_factory=dict)

    @classmethod
    def unlabeled(cls) -> "MetricVerdict":
        """Nothing was evaluated — no output, or no usable metric result."""
        return cls(label="", labeler="", model_score=0.0)

    @classmethod
    def error(cls, metric_names: List[str]) -> "MetricVerdict":
        """Evaluation raised."""
        return cls(label="error", labeler=", ".join(metric_names), model_score=0.0)

    def as_payload(self) -> Dict[str, Any]:
        """The four fields every caller writes, whether to an event or to ``test_metadata``."""
        return {
            "label": self.label,
            "labeler": self.labeler,
            "model_score": self.model_score,
            "metrics": self.metrics,
        }


_EXPLORER_LABEL_BY_OUTCOME = {
    "pass": "pass",
    "fail": "fail",
    # Neither a pass nor a fail, so the test stays unlabelled; its metrics say why.
    "inconclusive": "",
    "error": "error",
}


def _metric_label(result: Dict[str, Any]) -> str:
    """One metric's own label; empty when it reached no verdict."""
    if result.get("error"):
        return "error"
    return {True: "pass", False: "fail"}.get(result.get("is_successful"), "")


def aggregate_metric_verdict(
    metric_results: Dict[str, Any],
    metric_names: List[str],
) -> Optional[MetricVerdict]:
    """Aggregate raw per-metric results into one verdict.

    Passes only when every metric passed; the score is the mean across metrics. Returns
    ``None`` when no result is usable, which every caller treats as "no metric results".

    Uses the single classifier in app/outcomes.py -- see
    playground/outcome-model/inventory.md section 4.1. One intentional
    behavior change from the old inline "all(is_successful)" check: a
    metric that crashed while evaluating (carries an `error` key) now
    labels the whole verdict "error" rather than being indistinguishable
    from a metric that legitimately failed (the same bug 5 fix applied
    everywhere else this rule was duplicated).
    """
    from rhesis.backend.app.outcomes import classify_metrics, outcome_of

    valid = {k: v for k, v in metric_results.items() if isinstance(v, dict)}
    if not valid:
        return None

    # Only real scores count: not one with nothing to judge, or with no verdict and no score.
    applied = {k: v for k, v in valid.items() if not v.get("not_applicable")}
    scores = [s for v in applied.values() if (s := v.get("score", 0.0)) is not None]
    execution, verdict = classify_metrics(valid)
    return MetricVerdict(
        label=_EXPLORER_LABEL_BY_OUTCOME[outcome_of(execution, verdict).value],
        labeler=", ".join(metric_names),
        model_score=sum(scores) / len(scores) if scores else 0.0,
        metrics=build_metrics_summary_for_response(valid),
        per_metric=valid,
    )


def resolve_sdk_metrics(
    db: Session,
    organization_id: str,
    user_id: str,
    metric_names: List[str],
) -> List[Tuple[Any, MetricConfig]]:
    """Resolve metric names from the DB and instantiate SDK metric objects.

    Returns a list of tuples containing the ready-to-use SDK ``BaseMetric`` instances
    and their corresponding ``MetricConfig``.

    Raises ``ValueError`` when a requested metric name does not exist
    or none of the resolved metrics could be instantiated.
    """
    name_clauses = " or ".join(f"name eq '{n}'" for n in metric_names)
    resolved = get_metrics(
        db,
        skip=0,
        limit=len(metric_names),
        filter=name_clauses,
        organization_id=organization_id,
    )
    found_names = {m.name for m in resolved}
    missing = [n for n in metric_names if n not in found_names]
    if missing:
        raise UserFacingValueError(f"Metric does not exist: {', '.join(missing)}")

    model = resolve_model(db, user_id, "evaluation")
    text_model = text_model_for(db, user_id, model)

    sdk_metrics: List[Tuple[Any, MetricConfig]] = []
    for m in resolved:
        cfg = metric_model_to_config(m)
        backend_raw = getattr(cfg.backend, "value", cfg.backend)
        backend = backend_raw if isinstance(backend_raw, str) else "rhesis"
        class_name = cfg.class_name
        if not class_name or not backend:
            continue
        params = dataclasses.asdict(cfg)
        params.pop("class_name", None)
        params.pop("backend", None)
        if model is not None:
            params["model"] = model
        try:
            metric = create_metric(backend, class_name, params, text_model)
            sdk_metrics.append((metric, cfg))
        except Exception as exc:
            logger.warning(f"Failed to create SDK metric {class_name}: {exc}")

    if not sdk_metrics:
        raise UserFacingValueError("No valid SDK metrics could be created")

    return sdk_metrics


async def run_metrics_on_text(
    sdk_metrics: List[Tuple[Any, MetricConfig]],
    input_text: str,
    output_text: str,
    trace_loader: Optional[Callable[[], Any]] = None,
) -> Dict[str, Any]:
    """Run all *sdk_metrics* against a single (input, output) pair.

    Metrics are evaluated **concurrently** via ``asyncio.gather`` so that
    independent LLM/rubric calls overlap rather than running serially.
    ``trace_loader`` reads the trace the endpoint call left, when the output was just
    generated; without it the trace is built from the pair and has no timing.

    Returns a dict keyed by metric name with ``score`` and
    ``is_successful`` for each metric that succeeded.
    """
    from rhesis.backend.metrics.applicability import applies
    from rhesis.backend.metrics.inputs import EvaluationInputs, ResponseTrace
    from rhesis.backend.metrics.metric_config import a_evaluate_metric
    from rhesis.backend.metrics.score_evaluator import ScoreEvaluator

    score_evaluator = ScoreEvaluator()
    inputs = EvaluationInputs(
        trace=ResponseTrace(input=input_text, output=output_text, loader=trace_loader)
    )
    # Explorer rows carry no expectations, so metrics that compare with them don't apply.
    sdk_metrics = [(m, c) for m, c in sdk_metrics if applies(c, inputs.expectations)]

    def _verdict(result, config) -> Optional[bool]:
        if result.details and "is_successful" in result.details:
            return result.details["is_successful"]
        return score_evaluator.evaluate_score(
            score=result.score,
            threshold=config.threshold,
            threshold_operator=config.threshold_operator,
            reference_score=config.reference_score,
            categories=config.categories,
            passing_categories=config.passing_categories,
        )

    async def _eval_single(metric, config) -> Tuple[str, Dict[str, Any]]:
        # As a test run does: on what the metric's target picks, when it has one.
        result = await a_evaluate_metric(
            metric, inputs, config.target, lambda r: _verdict(r, config)
        )
        details = result.details or {}
        error = reported_error(result)
        if error:
            return metric.name, _error_entry(error, details.get("reason"))
        if details.get("not_applicable"):
            return metric.name, _not_applicable_entry(details.get("reason"))
        is_successful = _verdict(result, config)

        score = result.score
        if score is None or not isinstance(score, (int, float)):
            score = None if is_successful is None else 0.0 if is_successful else 1.0

        reason = details.get("reason")
        serialized_details = _serialize_details_for_api(details)

        entry: Dict[str, Any] = {
            "score": score,
            "is_successful": is_successful,
        }
        if reason is not None:
            entry["reason"] = reason
        if serialized_details:
            entry["details"] = serialized_details

        return metric.name, entry

    results = await asyncio.gather(
        *[_eval_single(m, c) for m, c in sdk_metrics],
        return_exceptions=True,
    )

    metric_results: Dict[str, Any] = {}
    for i, res in enumerate(results):
        if isinstance(res, BaseException):
            metric_name = sdk_metrics[i][0].name
            logger.warning("Metric %s failed: %s", metric_name, res, exc_info=res)
            # An error, not a missing result: the verdict must not come from the others alone.
            metric_results[metric_name] = _error_entry(str(res) or type(res).__name__)
            continue
        name, entry = res  # type: ignore[misc]
        metric_results[name] = entry

    return metric_results


def _not_applicable_entry(reason: Optional[str]) -> Dict[str, Any]:
    return {"score": 0.0, "is_successful": None, "not_applicable": True, "reason": reason}


def _error_entry(error: str, reason: Optional[str] = None) -> Dict[str, Any]:
    return {"score": 0.0, "is_successful": None, "reason": reason or error, "error": error}


@dataclass(frozen=True)
class _EvaluationTarget:
    """The plain data one test contributes to an evaluation run.

    Read off the ORM object in the prefetch thread so the concurrent evaluations,
    which run on the event loop, never touch the session.
    """

    test_id: str
    input_text: str
    existing_meta: ExplorerTestMetadata


def _collect_evaluation_targets(
    db: Session,
    test_set_identifier: str,
    organization_id: str,
    user_id: str,
    test_ids: Optional[List[UUID]],
    topic: Optional[str],
    include_subtopics: bool,
    overwrite: bool,
) -> Tuple[List[Any], List[_EvaluationTarget], int]:
    """Resolve the test set and reduce its eligible tests to evaluation targets.

    Runs in a worker thread. Returns the eligible ORM tests (kept only so the write
    at the end can reuse them, on the same session and never concurrently), the plain
    targets the evaluation coroutines work from, and the skipped count.
    """
    db_test_set = test_set_crud.resolve_test_set(
        test_set_identifier, db, organization_id=organization_id
    )
    if db_test_set is None:
        raise ValueError(f"Test set not found with identifier: {test_set_identifier}")

    tests = _get_test_set_tests_from_db(db, db_test_set.id, organization_id, user_id)

    candidates = _build_eligible_tests(tests, test_ids, topic, include_subtopics)
    # Only needed to answer "is this already labelled", so it is skipped entirely
    # when the caller has said to overwrite whatever is there.
    annotations = {} if overwrite else get_annotations_for_tests(db, [c.id for c in candidates])

    eligible: List[Any] = []
    targets: List[_EvaluationTarget] = []
    skipped = 0
    for t in candidates:
        meta = t.test_metadata or {}
        # A person's label counts as a label here, the same as a metric's. It
        # lives in an annotation rather than the metadata, so leaving it out
        # would re-score exactly the tests someone has already judged.
        # Metrics without a label mean it was judged, with no verdict.
        already_labelled = bool(meta.get("label", "").strip() or meta.get("metrics")) or any(
            label_of(annotation) for annotation in entity_level(annotations.get(t.id, ()))
        )
        if not overwrite and already_labelled:
            skipped += 1
            continue
        eligible.append(t)
        targets.append(
            _EvaluationTarget(
                test_id=str(t.id),
                input_text=(t.prompt.content or "").strip(),
                existing_meta=parse_explorer_test_metadata(t.test_metadata),
            )
        )

    return eligible, targets, skipped


async def evaluate_tests_for_explorer_set(
    db: Session,
    test_set_identifier: str,
    organization_id: str,
    user_id: str,
    metric_names: List[str],
    test_ids: Optional[List[UUID]] = None,
    topic: Optional[str] = None,
    include_subtopics: bool = True,
    overwrite: bool = False,
) -> EvaluateResponse:
    """Evaluate explorer test-set tests with the specified metrics.

    Uses SDK metric instances directly via ``a_evaluate`` with up to
    ``EVAL_MAX_CONCURRENCY`` items evaluated concurrently.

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
    metric_names : list of str
        Metric names to evaluate (must exist in the organization)
    test_ids : list of UUID, optional
        Limit evaluation to these test IDs
    topic : str, optional
        Limit evaluation to tests under this topic path
    include_subtopics : bool, default True
        When topic is set, include subtopics or not
    overwrite : bool, default False
        If False, tests that already have evaluation results will be skipped.

    Returns
    -------
    EvaluateResponse
        Counts plus the per-test ``results`` and ``failed`` items.

    Raises
    ------
    ValueError
        If any metric name does not exist or the test set is not found.
    """
    sdk_metrics = await anyio.to_thread.run_sync(
        resolve_sdk_metrics, db, organization_id, user_id, metric_names
    )

    eligible, targets, skipped = await anyio.to_thread.run_sync(
        _collect_evaluation_targets,
        db,
        test_set_identifier,
        organization_id,
        user_id,
        test_ids,
        topic,
        include_subtopics,
        overwrite,
    )

    async def _evaluate_test(
        target: _EvaluationTarget,
    ) -> Tuple[Dict[str, Any], Optional[ExplorerTestMetadata]]:
        """Evaluate one target, returning its outcome and the metadata to persist.

        Returns the metadata rather than assigning it: these run concurrently, so the
        writes are applied together once all have landed, in one worker thread.
        A None metadata means this outcome writes nothing.
        """
        test_id_str = target.test_id
        input_text = target.input_text
        existing_meta = target.existing_meta
        output_text = existing_meta.output or ""

        if not output_text or output_text == NO_OUTPUT:
            logger.warning(
                f"Test {test_id_str} has no output to evaluate — run generate_outputs first"
            )
            return {"status": "failed", "test_id": test_id_str, "error": "no output"}, None

        try:
            metric_results = await run_metrics_on_text(sdk_metrics, input_text, output_text)

            verdict = aggregate_metric_verdict(metric_results, metric_names)
            if verdict is None:
                logger.warning(f"No valid metric results for test {test_id_str}")
                return {
                    "status": "failed",
                    "test_id": test_id_str,
                    "error": "no metric results",
                }, None

            meta = existing_meta.model_copy()
            meta.label = verdict.label
            meta.labeler = verdict.labeler
            meta.model_score = verdict.model_score
            meta.metrics = verdict.metrics
            if len(sdk_metrics) > 1:
                meta.evaluation = [
                    {
                        "label": _metric_label(r),
                        "labeler": key,
                        "model_score": r.get("score") or 0.0,
                    }
                    for key, r in verdict.per_metric.items()
                    if not r.get("not_applicable")
                ]
            else:
                meta.evaluation = None

            return {
                "status": "ok",
                "test_id": test_id_str,
                **verdict.as_payload(),
            }, meta

        except Exception as e:
            logger.warning(
                f"Evaluation failed for test {test_id_str}: {e}",
                exc_info=True,
            )
            error_verdict = MetricVerdict.error(metric_names)
            meta = existing_meta.model_copy()
            meta.label = error_verdict.label
            meta.labeler = error_verdict.labeler
            meta.model_score = error_verdict.model_score
            meta.metrics = None  # absent, not null — matches what readers expect
            return {
                "status": "failed",
                "test_id": test_id_str,
                "error": stream_error_message(e),
            }, meta

    semaphore = asyncio.Semaphore(EVAL_MAX_CONCURRENCY)

    async def _bounded(target: _EvaluationTarget):
        async with semaphore:
            return await _evaluate_test(target)

    evaluated = list(await asyncio.gather(*(_bounded(t) for t in targets)))

    # gather preserves order, so each outcome still lines up with its test.
    updates = [
        (test, meta)
        for test, (_, meta) in zip(eligible, evaluated, strict=True)
        if meta is not None
    ]
    await anyio.to_thread.run_sync(set_explorer_test_metadata, db, updates)
    all_outcomes = [outcome for outcome, _ in evaluated]

    results = [
        EvaluateResultItem(
            test_id=o["test_id"],
            label=o["label"],
            labeler=o["labeler"],
            model_score=o["model_score"],
            metrics=o.get("metrics"),
        )
        for o in all_outcomes
        if o["status"] == "ok"
    ]
    failed = [
        EvaluateFailedItem(test_id=o["test_id"], error=o["error"])
        for o in all_outcomes
        if o["status"] == "failed"
    ]

    logger.info(
        f"Evaluate: test_set={test_set_identifier}, "
        f"metrics={metric_names!r}, topic={topic!r}, "
        f"evaluated={len(results)}, skipped={skipped}, failed={len(failed)}"
    )

    return EvaluateResponse(
        evaluated=len(results),
        skipped=skipped,
        results=results,
        failed=failed,
    )
