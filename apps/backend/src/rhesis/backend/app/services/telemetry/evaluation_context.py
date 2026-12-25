"""What a trace evaluation needs from its project: metrics, judge model, evaluator.

Every evaluation of a project needs the same metrics and judge model, and resolving
them reads several rows and decrypts a key, so both are cached per (organization,
project) for ``TRACE_EVAL_CONTEXT_TTL_SECONDS`` (see ``trace_metrics_config``).
Failures are never cached: the next evaluation resolves again.
"""

import logging
from typing import Any, Collection, Dict, List, Optional, Tuple
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import ENDPOINT_ID_SPAN_ATTRIBUTE
from rhesis.backend.app.crud.metric import get_metrics_by_ids
from rhesis.backend.app.crud.organization import get_organization
from rhesis.backend.app.crud.project import find_project
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.quota.enforcement import QuotaExceededError, enforce_quota
from rhesis.backend.app.services.evaluation_settings import (
    resolve_project_evaluation_timeout,
)
from rhesis.backend.app.services.telemetry.trace_metrics_config import (
    context_ttl_seconds,
    evaluation_enabled,
    project_trace_metrics_config,
)
from rhesis.backend.app.utils.ttl_cache import TTLCache
from rhesis.backend.metrics.applicability import metric_target
from rhesis.backend.metrics.metric_config import MetricConfig, validate_metric_configs

logger = logging.getLogger(__name__)

_metric_configs = TTLCache(context_ttl_seconds)
_judge_models = TTLCache(context_ttl_seconds)

# When a production trace is judged. Each metric is judged once, in the phase its target needs.
TURN_PHASE = "turn"  # Each turn of a conversation, as it arrives.
TRACE_PHASE = "trace"  # A trace that can't join a conversation: a conversation of one turn.
CONVERSATION_PHASE = "conversation"  # A conversation, once it has gone quiet.

_WHOLE_TRACE_TARGETS = frozenset({"conversation", "run"})


def judged_in_phase(target: Optional[str], phase: str) -> bool:
    """Whether a metric with *target* is judged in *phase*.

    ``conversation`` and ``run`` need every turn, so in a conversation they wait for it to
    go quiet. Turn and per-span targets are judged as each turn arrives. A metric whose
    target is unknown is judged on each turn. A trace that can't join a conversation has its
    one turn already, so every metric is judged on it at once, the conversation's too.
    """
    if phase == CONVERSATION_PHASE:
        return target in _WHOLE_TRACE_TARGETS
    if phase == TURN_PHASE:
        return target not in _WHOLE_TRACE_TARGETS
    return True


def load_project_trace_metrics(
    db: Session, organization_id: str, config: Dict[str, Any], phase: str
) -> List[Any]:
    """The metrics a project assigned to its traces (``config["metric_ids"]``) that are
    judged in *phase* (``TURN_PHASE``, ``TRACE_PHASE`` or ``CONVERSATION_PHASE``)."""
    metrics = get_metrics_by_ids(db, organization_id, config.get("metric_ids") or [])
    return [m for m in metrics if judged_in_phase(metric_target(m), phase)]


def load_metric_configs(
    db: Session, organization_id: str, metric_ids: Collection[str], phase: str
) -> Tuple[List[MetricConfig], Dict[str, Any]]:
    """The metrics among ``metric_ids`` judged in *phase*, read now, without the cache."""
    metrics = get_metrics_by_ids(db, organization_id, list(metric_ids))
    return validate_metric_configs([m for m in metrics if judged_in_phase(metric_target(m), phase)])


def project_metric_configs(
    db: Session,
    organization_id: str,
    project_id: str,
    config: Dict[str, Any],
    phase: str,
    metric_ids: Optional[Collection[str]] = None,
) -> Tuple[List[MetricConfig], Dict[str, Any]]:
    """The project's metrics judged in *phase*: valid configs, and error results for the rest.

    ``metric_ids`` (a re-score) judges only those metrics, read fresh: a re-score usually
    follows a change to a metric's target, which the cache would still hide.

    Plain configs and result dicts, not ORM rows: they are shared across threads and
    sessions, and building a config reads the metric's lazy relationships, which must
    happen inside the read transaction, not during the judge calls. A metric that
    cannot be built gets an error result, as the evaluator gives it, and the others
    still run.
    """

    def load() -> Tuple[List[MetricConfig], Dict[str, Any]]:
        metrics = load_project_trace_metrics(db, organization_id, config, phase=phase)
        return validate_metric_configs(metrics)

    if metric_ids is not None:
        return load_metric_configs(db, organization_id, metric_ids, phase)
    key = (str(organization_id), str(project_id), phase, tuple(config.get("metric_ids") or ()))
    return _metric_configs.get_or_load(key, load)


def may_join_conversation(db: Session, root_span: Any) -> bool:
    """Whether a root with no conversation id may still be linked as a conversation's first
    turn: it came through an endpoint that holds conversations (``EndpointCapabilities``)."""
    from rhesis.backend.app.models.endpoint import Endpoint
    from rhesis.backend.app.services.endpoint_report import endpoint_capabilities

    endpoint_id = (root_span.attributes or {}).get(ENDPOINT_ID_SPAN_ATTRIBUTE)
    try:
        endpoint = db.get(Endpoint, UUID(str(endpoint_id))) if endpoint_id else None
    except ValueError:
        return False
    if endpoint is None:
        return False
    capabilities = endpoint_capabilities(endpoint)
    return capabilities.multi_turn or capabilities.takes_history


def judges_conversations(db: Session, organization_id: str, project_id: str) -> bool:
    """Whether the project judges any trace metric on the conversation or run target."""
    config = project_trace_metrics_config(db, organization_id, project_id)
    if not evaluation_enabled(config):
        return False
    configs, invalid = project_metric_configs(
        db, organization_id, project_id, config, CONVERSATION_PHASE
    )
    return bool(configs or invalid)


def project_judge_principal(db: Session, project_id: str) -> Any:
    """The user whose models judge the project's traces: its owner, else its creator; None
    when the project has neither."""
    from rhesis.backend.app.models.user import User

    project = find_project(db, project_id)
    # By id, not the relationships, which request sessions refuse to lazy-load.
    user_id = (project.owner_id or project.user_id) if project else None
    return db.get(User, user_id) if user_id else None


def project_judge_models(
    db: Session,
    organization_id: str,
    project_id: str,
    trace_id: Optional[str] = None,
    model_id: Optional[str] = None,
):
    """The project's ``(evaluation model, text model)``, or ``(None, None)`` if unresolvable.
    ``model_id`` (a re-score's pick) wins over the project's own judge.

    Resolving them reads the project, its owner, the model row and decrypts the key.

    Raises:
        QuotaExceededError: the organization is at its model token limit.
    """
    from rhesis.backend.app.config.settings import get_model_settings
    from rhesis.backend.app.utils.user_model_utils import (
        resolve_default_hosted_model,
        resolve_model,
        text_model_for,
    )

    # Cached across threads: these are SDK model objects, not ORM rows; nothing in them
    # is bound to a session.
    def load():
        project_user = project_judge_principal(db, project_id)
        if project_user:
            default_model = resolve_model(db, project_user, "evaluation", override=model_id)
            return default_model, text_model_for(db, project_user, default_model)
        model = resolve_default_hosted_model(
            get_model_settings().evaluation_model, db, organization_id
        )
        return model, None

    try:
        key = (str(organization_id), str(project_id), str(model_id or ""))
        return _judge_models.get_or_load(key, load)
    except QuotaExceededError:
        raise  # The caller marks the trace skipped.
    except Exception as e:
        # Not cached (the loader raised), so the next trace tries again.
        logger.warning(
            f"Failed to get default evaluation model for project {project_id} "
            f"(trace {trace_id}): {e}"
        )
        return None, None


def build_evaluator(
    db: Session,
    project_id: str,
    trace_id: str,
    organization_id: str,
    model_id: Optional[str] = None,
):
    """The evaluator with the project's evaluation model, or ``model_id`` when given.

    Built only once there is something to evaluate, so the quota check below runs
    only for a phase that would really call the model. The models are cached, so the
    token-limit check for a hosted model runs here on every trace, not only on a miss.

    Raises:
        QuotaExceededError: the organization is at its model token limit.
    """
    from rhesis.backend.metrics.evaluator import MetricEvaluator

    default_model, text_model = project_judge_models(
        db, organization_id, project_id, trace_id, model_id
    )
    if getattr(default_model, "usage_metered", None) is True:
        organization = get_organization(db, organization_id)
        enforce_quota(db, str(organization_id), organization, QuotaResource.MODEL_TOKENS)

    # require_model: without a resolved judge the SDK would build its own default
    # model, which carries no usage stamp.
    return MetricEvaluator(
        model=default_model,
        text_model=text_model,
        db=db,
        organization_id=organization_id,
        require_model=True,
        evaluation_timeout=resolve_project_evaluation_timeout(db, project_id),
    )


def merge_metric_results(
    results: Optional[Dict[str, Any]], invalid: Dict[str, Any]
) -> Dict[str, Any]:
    """The evaluator's results plus the error results of metrics that could not be built."""
    return {**(results or {}), **invalid}
