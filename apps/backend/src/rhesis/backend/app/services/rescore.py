"""A re-score: a new run that judges existing traces again, keeping the old results.

It judges a test run's traces (``source_run_id``) or a window of production traces, never
both, and is recorded on the run as ``run_config["rescore"]``. The metrics it picked and its
judge model sit under the run's usual keys, and the traces it covered are the ones its
``metric_result`` rows point at. The work is ``jobs/execution/rescore.py``.
"""

from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from pydantic import UUID4, BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.constants import RunMetricKey
from rhesis.backend.app.crud.job import newest_active_job
from rhesis.backend.app.crud.metric import get_metrics_by_ids
from rhesis.backend.app.crud.project import find_project
from rhesis.backend.app.crud.telemetry import newest_trace_ids, root_span_counts
from rhesis.backend.app.schemas.telemetry import MAX_RESCORE_TRACES
from rhesis.backend.app.schemas.test_run import RescoreSource
from rhesis.backend.app.services.job_deadlines import (
    QUEUED_JOB_WINDOW,
    RUN_JOB_TYPE,
    running_job_window,
)
from rhesis.backend.app.services.run_config import RunConfigKey, build_run_config, run_config_of
from rhesis.backend.app.services.telemetry.trace_metrics_config import trace_metrics_config
from rhesis.backend.metrics.applicability import EXPECTATION_NOUNS, required_expectations

#: The settings a test re-score keeps from the run it judges, so its plan covers the same tests.
_KEPT_FROM_SOURCE = (
    RunConfigKey.TESTS_TAGGED.value,
    RunConfigKey.TESTS_TAGGED_MATCH.value,
    RunConfigKey.ONLY_TEST_IDS.value,
)


class InvalidRescore(ValueError):
    """A re-score that can't start as asked (422)."""


class RescoreWindow(BaseModel):
    """Production traces of one project: the newest up to ``limit`` among ``trace_ids``, or
    those whose roots match the environment, time range and filter. A trace a test run
    produced is never in a window."""

    model_config = ConfigDict(extra="forbid", populate_by_name=True)

    environment: Optional[str] = None
    from_: Optional[datetime] = Field(default=None, alias="from")
    to: Optional[datetime] = None
    #: Target conditions a turn's root must meet, as the project's production filter takes.
    filter: Optional[List[Dict[str, Any]]] = None
    trace_ids: Optional[List[str]] = Field(
        default=None, min_length=1, max_length=MAX_RESCORE_TRACES
    )
    limit: int = Field(default=MAX_RESCORE_TRACES, ge=1, le=MAX_RESCORE_TRACES)

    @field_validator("filter")
    @classmethod
    def _readable_filter(cls, value: Optional[List[Dict[str, Any]]]) -> Any:
        if value:
            from rhesis.sdk.metrics.conditions import conditions

            conditions(value)
        return value or None

    @model_validator(mode="after")
    def _one_way_to_pick(self) -> "RescoreWindow":
        filters = (self.environment, self.from_, self.to, self.filter)
        if self.trace_ids is not None and any(value is not None for value in filters):
            raise ValueError("Name trace_ids or filter by environment, time and filter, not both")
        return self

    def traces(self, db: Session, project_id: Any) -> Tuple[List[str], int]:
        """The window's trace ids, newest first, and how many matched before the limit."""
        return newest_trace_ids(
            db,
            project_id,
            self.limit,
            trace_ids=self.trace_ids,
            since=self.from_,
            until=self.to,
            environment=self.environment,
            conditions=self.filter,
            production_only=True,
        )


class Rescore(BaseModel):
    """What a re-score judges again: a test run's traces, or a production window."""

    model_config = ConfigDict(extra="forbid")

    source_run_id: Optional[UUID4] = None
    window: Optional[RescoreWindow] = None

    @model_validator(mode="after")
    def _one_source(self) -> "Rescore":
        if (self.source_run_id is None) == (self.window is None):
            raise ValueError("A re-score judges a source run or a window, not both")
        return self

    def stored(self) -> Dict[str, Any]:
        return self.model_dump(mode="json", by_alias=True, exclude_none=True)


def rescore_of(test_run: Any) -> Optional[Rescore]:
    """The run's re-score, or None for a run that called its endpoint."""
    stored = run_config_of(test_run).get(RunConfigKey.RESCORE.value)
    return Rescore.model_validate(stored) if stored else None


def rescore_sources(db: Session, runs: List[Any]) -> Dict[str, RescoreSource]:
    """The run each re-score of a test run among ``runs`` judged again, by run id."""
    source_ids = {}
    for run in runs:
        rescore = rescore_of(run)
        if rescore is not None and rescore.source_run_id is not None:
            source_ids[str(run.id)] = rescore.source_run_id
    if not source_ids:
        return {}
    names = dict(
        db.query(models.TestRun.id, models.TestRun.name)
        .filter(models.TestRun.id.in_(set(source_ids.values())))
        .all()
    )
    return {
        run_id: RescoreSource(id=source_id, name=names.get(source_id))
        for run_id, source_id in source_ids.items()
    }


def source_result_count(db: Session, source_run_id: Any) -> int:
    """The results of the run a re-score judges again, one per test and repeat."""
    from rhesis.backend.app.crud.test_result import newest_result_ids

    return len(newest_result_ids(db, source_run_id))


def rescored_count(db: Session, test_run: Any) -> int:
    """How many traces the re-score run will judge."""
    rescore = rescore_of(test_run)
    if rescore.source_run_id is not None:
        return source_result_count(db, rescore.source_run_id)
    return len(rescore.window.traces(db, test_run.project_id)[0])


def _stored_rescore(rescore: Rescore, **settings: Any) -> Dict[str, Any]:
    run_config = build_run_config(**settings)
    run_config[RunConfigKey.RESCORE.value] = rescore.stored()
    return run_config


def _checked_source(db: Session, source: models.TestRun) -> int:
    """How many results ``source`` holds to judge again.

    Raises:
        InvalidRescore: it has none, or its test set is gone.
    """
    if source.test_set is None or source.test_set.deleted_at is not None:
        raise InvalidRescore("This run's test set has been deleted, so it can't be re-scored.")
    results = source_result_count(db, source.id)
    if not results:
        raise InvalidRescore("This run has no results to re-score.")
    return results


def rescore_test_run(
    db: Session,
    user: models.User,
    source: models.TestRun,
    *,
    metrics: Optional[List[Dict[str, Any]]] = None,
    evaluation_model_id: Any = None,
) -> Tuple[Any, models.TestRun]:
    """Start a run that judges ``source``'s traces again, with ``metrics`` picked (or every
    scope's) and ``evaluation_model_id`` as the judge. Returns ``(task, run)``.

    Raises:
        InvalidRescore: the run has no results, or its test set is gone.
    """
    from rhesis.backend.app.schemas.test_set import MetricsSource
    from rhesis.backend.app.services.test_run_launch import start_run
    from rhesis.backend.app.services.test_set import enforce_test_execution_quota

    results = _checked_source(db, source)
    enforce_test_execution_quota(db, str(user.organization_id), str(user.id), results)
    run_config = _stored_rescore(
        Rescore(source_run_id=source.id),
        metrics=metrics,
        metrics_source=MetricsSource.EXECUTION_TIME.value if metrics else None,
        evaluation_model_id=evaluation_model_id,
    )
    kept = run_config_of(source)
    run_config.update({key: kept[key] for key in _KEPT_FROM_SOURCE if kept.get(key)})
    return start_run(
        db,
        user,
        check_quota=False,
        test_set=source.test_set,
        endpoint_id=source.endpoint_id,
        run_config=run_config,
    )


def window_metrics(
    db: Session, organization_id: str, project: models.Project, metric_ids: Optional[List[Any]]
) -> List[models.Metric]:
    """The metrics a window re-score judges: those asked for, else the project's trace metrics.

    Any metric available in the project may be asked for; judging one here does not add it
    to the project's trace metrics. Empty when the project has none and none was asked for:
    the plan still counts the traces, and ``rescore_window`` refuses to start.

    Raises:
        InvalidRescore: one isn't a metric of the project or the organization.
    """
    assigned = trace_metrics_config(project).get("metric_ids") or []
    return _metrics(db, organization_id, metric_ids or assigned)


def _metrics(db: Session, organization_id: str, ids: List[Any]) -> List[models.Metric]:
    wanted = [str(i) for i in ids]
    found = {str(m.id): m for m in get_metrics_by_ids(db, organization_id, wanted)}
    missing = [i for i in wanted if i not in found]
    if missing:
        raise InvalidRescore(f"Metrics not found: {', '.join(missing)}")
    return [found[i] for i in wanted]


def _entries(metrics: List[models.Metric]) -> List[Dict[str, str]]:
    return [
        {RunMetricKey.ID.value: str(m.id), RunMetricKey.NAME.value: m.name or m.class_name}
        for m in metrics
    ]


def metric_entries(db: Session, organization_id: str, ids: List[Any]) -> List[Dict[str, str]]:
    """``ids`` as run metric entries (``{id, name}``).

    Raises:
        InvalidRescore: one isn't a metric of the organization.
    """
    return _entries(_metrics(db, organization_id, ids))


def _metric_warnings(metrics: List[models.Metric]) -> List[str]:
    """One line per metric that compares with what a test expects, which a production trace
    never carries, so it gives no verdict. A warning, not a refusal: the others still judge."""
    return [
        f"{metric.name or metric.class_name} compares with what a test expects "
        f"({', '.join(EXPECTATION_NOUNS.get(n, n) for n in needs)}), which a stored trace "
        "does not carry. Its result will be not applicable."
        for metric in metrics
        if (needs := required_expectations(metric))
    ]


class WindowPlan(BaseModel):
    """What a window re-score covers, counted before it starts."""

    project_id: UUID4
    window: RescoreWindow
    metrics: List[Dict[str, str]]
    traces: int
    matched: int
    turns: int
    conversations: int
    warnings: List[str] = Field(default_factory=list)


def plan_window(
    db: Session,
    organization_id: str,
    project_id: Any,
    window: RescoreWindow,
    metric_ids: Optional[List[Any]] = None,
) -> WindowPlan:
    """Count what a window re-score would judge. ``db`` is scoped to the project.

    Raises:
        InvalidRescore: the project is missing, or a metric was not found.
    """
    project = find_project(db, str(project_id))
    if project is None:
        raise InvalidRescore(f"Project {project_id} not found")
    metrics = window_metrics(db, organization_id, project, metric_ids)
    if window.trace_ids is None and window.to is None:
        # Fixed now, so running it again judges the same traces.
        window = window.model_copy(update={"to": datetime.now(timezone.utc)})
    trace_ids, matched = window.traces(db, project.id)
    turns, conversations = root_span_counts(db, project.id, trace_ids)
    return WindowPlan(
        project_id=project.id,
        window=window,
        metrics=_entries(metrics),
        traces=len(trace_ids),
        matched=matched,
        turns=turns,
        conversations=conversations,
        warnings=_metric_warnings(metrics),
    )


def running_window_rescore(
    db: Session, organization_id: str, project_id: Any
) -> Optional[models.Job]:
    """The project's production re-score still queued or running, if it has one, so a drawer
    opened again shows that job. ``db`` is scoped to the project."""
    now = datetime.now(timezone.utc)
    window_runs = select(models.TestRun.id).where(
        models.TestRun.project_id == project_id,
        models.TestRun.run_config[RunConfigKey.RESCORE.value].has_key("window"),
    )
    return newest_active_job(
        db,
        organization_id,
        project_id,
        now - QUEUED_JOB_WINDOW,
        {RUN_JOB_TYPE: now - running_job_window(RUN_JOB_TYPE)},
        entity_ids=window_runs,
    )


def rescore_window(
    db: Session, user: models.User, plan: WindowPlan, evaluation_model_id: Any = None
) -> Tuple[Any, models.TestRun]:
    """Start the window re-score ``plan`` counted, judged by ``evaluation_model_id`` or the
    project's judge. Returns ``(task, run)``.

    Raises:
        InvalidRescore: no stored production trace matches, or no metric to judge with.
    """
    if not plan.traces:
        raise InvalidRescore("No stored production traces match.")
    if not plan.metrics:
        raise InvalidRescore(
            "This project has no trace metrics of its own. Choose the metrics to re-score with."
        )
    rescore = Rescore(window=plan.window)
    return _start_window(db, user, plan.project_id, rescore, plan.metrics, evaluation_model_id)


def _start_window(
    db: Session,
    user: models.User,
    project_id: Any,
    rescore: Rescore,
    metrics: Any,
    evaluation_model_id: Any,
) -> Tuple[Any, models.TestRun]:
    from rhesis.backend.app.services.test_run_launch import start_run

    return start_run(
        db,
        user,
        check_quota=False,
        test_set=None,
        endpoint_id=None,
        project_id=project_id,
        run_config=_stored_rescore(
            rescore, metrics=metrics, evaluation_model_id=evaluation_model_id
        ),
    )


def rescore_again(db: Session, user: models.User, test_run: models.TestRun) -> Tuple[Any, Any]:
    """Judge the traces ``test_run`` (a re-score) judged again, with the same picks and judge.
    A window's end was fixed when it started, so it covers the same traces.

    Raises:
        InvalidRescore: the run it judged is gone, or as ``rescore_test_run``.
    """
    from rhesis.backend.app.crud.test_run import get_test_run

    rescore = rescore_of(test_run)
    run_config = run_config_of(test_run)
    if rescore.window is not None:
        metrics = run_config.get(RunConfigKey.METRICS.value)
        judge = run_config.get(RunConfigKey.EVALUATION_MODEL_ID.value)
        return _start_window(db, user, test_run.project_id, rescore, metrics, judge)

    source = get_test_run(db, rescore.source_run_id, organization_id=str(user.organization_id))
    if source is None:
        raise InvalidRescore("The run this re-score judged has been deleted.")
    return rescore_test_run(
        db,
        user,
        source,
        metrics=run_config.get(RunConfigKey.METRICS.value),
        evaluation_model_id=run_config.get(RunConfigKey.EVALUATION_MODEL_ID.value),
    )


def plan_trace_rescore(
    db: Session, organization_id: str, request: Any
) -> Tuple[Any, Callable[[models.User], Tuple[Any, models.TestRun]]]:
    """What a ``/telemetry/rescore`` request (``TraceRescoreRequest``) re-scores, counted, and
    how to start it. ``test_run_id`` re-scores that run, its ``metric_ids`` picked; otherwise
    a window of the project's production traces. ``db`` is scoped to the project.

    Raises:
        InvalidRescore: the run or a metric is missing.
    """
    from rhesis.backend.app.crud.telemetry import trace_ids_of_test_results
    from rhesis.backend.app.crud.test_result import newest_result_ids
    from rhesis.backend.app.crud.test_run import get_test_run
    from rhesis.backend.app.schemas.telemetry import RescoredMetric, TraceRescoreResponse

    if request.test_run_id is None:
        window = RescoreWindow(
            environment=request.environment,
            from_=request.since,
            to=request.until,
            filter=request.filter,
            trace_ids=request.trace_ids,
            limit=request.limit,
        )
        plan = plan_window(db, organization_id, request.project_id, window, request.metric_ids)
        counts = plan.model_dump(
            include={"traces", "matched", "turns", "conversations", "warnings"}
        )
        return TraceRescoreResponse(
            **counts, metrics=[RescoredMetric(**m) for m in plan.metrics]
        ), lambda user: rescore_window(db, user, plan, request.evaluation_model_id)

    source = get_test_run(db, request.test_run_id, organization_id=organization_id)
    # The caller's permission was checked in the body's project, so the run must be in it.
    if source is None or source.project_id != request.project_id:
        raise InvalidRescore(f"Test run {request.test_run_id} not found in this project")
    from rhesis.backend.app.services.run_metrics import run_metric_entries

    picks = (
        run_metric_entries(db, organization_id, request.metrics)
        if request.metrics
        else metric_entries(db, organization_id, request.metric_ids or [])
    )
    _checked_source(db, source)
    result_ids = newest_result_ids(db, source.id)
    trace_ids = list(set(trace_ids_of_test_results(db, result_ids).values()))
    turns, conversations = root_span_counts(db, request.project_id, trace_ids)
    return TraceRescoreResponse(
        traces=len(result_ids),
        matched=len(result_ids),
        turns=turns,
        conversations=conversations,
        metrics=[RescoredMetric(id=m["id"], name=m["name"]) for m in picks],
    ), lambda user: rescore_test_run(
        db, user, source, metrics=picks or None, evaluation_model_id=request.evaluation_model_id
    )
