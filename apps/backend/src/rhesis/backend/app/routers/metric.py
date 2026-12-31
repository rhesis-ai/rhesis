import json
import logging
from typing import Any, Dict, List, Optional, Tuple, Union
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Request, Response
from pydantic import ValidationError
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.auth.capabilities import Permission, capability
from rhesis.backend.app.auth.principal import resolve_principal_from_request
from rhesis.backend.app.auth.rbac import authorize, denial, project_id_from_scope
from rhesis.backend.app.auth.user_utils import require_current_user_or_token
from rhesis.backend.app.config.settings import get_model_settings
from rhesis.backend.app.constants import (
    CODE_METRIC_CLASS,
    CODE_METRIC_CODE,
    MetricBackendType,
    MetricConfigKey,
    MetricType,
)
from rhesis.backend.app.crud import metric as metric_crud
from rhesis.backend.app.database import temporary_project_scope
from rhesis.backend.app.dependencies import (
    assert_project_access,
    get_tenant_context,
    get_tenant_db_session,
    per_user_rate_limit,
)
from rhesis.backend.app.error_handlers import internal_error
from rhesis.backend.app.models.user import User
from rhesis.backend.app.quota.enforcement import QuotaExceededError
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.schemas.endpoint_report import TargetAvailabilityReport
from rhesis.backend.app.schemas.metric import (
    check_updated_config,
    check_updated_names,
    check_updated_score_fields,
    named_expectations,
    read_target,
    supported_target_values,
)
from rhesis.backend.app.schemas.metric_types import ScoreType, ThresholdOperator
from rhesis.backend.app.services.code_metric.on_save import CodeCheck, check_code_on_save
from rhesis.backend.app.services.code_metric.review import CodeRefused
from rhesis.backend.app.services.endpoint_report import (
    DEFAULT_REPORT_DAYS,
    MAX_REPORT_DAYS,
    TargetNotPossible,
    find_endpoint,
    full_endpoint_report,
    metric_target_warnings,
)
from rhesis.backend.app.services.kept_in_file import (
    attach_file_of_requirements,
    attach_kept_in_file,
    refuse_metric_edit,
    refuse_requirement_metric_removal,
)
from rhesis.backend.app.services.metric_generation import build_generated_metric
from rhesis.backend.app.services.metric_target_choices import metrics_for_target
from rhesis.backend.app.services.metric_tuning import attach_tuning_case_counts
from rhesis.backend.app.services.saved_target import (
    SavedTargetNotFound,
    follow_saved_target,
    refuse_diverging_target,
    resolve_saved_target,
)
from rhesis.backend.app.services.telemetry.preview_slots import PreviewBusy, preview_slot
from rhesis.backend.app.services.telemetry.span_attributes import target_key_warnings
from rhesis.backend.app.utils.database_exceptions import handle_database_exceptions
from rhesis.backend.app.utils.decorators import with_count_header
from rhesis.backend.app.utils.model_errors import ModelConfigurationError
from rhesis.backend.app.utils.rate_limit import GENERATION_RATE_LIMIT
from rhesis.backend.app.utils.user_model_utils import (
    check_metric_model_fits,
    resolve_default_hosted_model,
    resolve_model,
)
from rhesis.sdk.models.base import BaseLLM

logger = logging.getLogger(__name__)

router = RhesisRouter(
    prefix="/metrics",
    tags=["metrics"],
    responses={404: {"description": "Not found"}},
    resource="metric",
)


def _refuse_decision_model_on_metric(db: Session, model_id, organization_id, score_type) -> None:
    """422 when a decision model (Jev) is set on a metric that isn't categorical."""
    # score_type is a ScoreType on the way in and a plain string on the stored row.
    score_type = getattr(score_type, "value", score_type)
    try:
        check_metric_model_fits(
            db, str(model_id) if model_id else None, str(organization_id), score_type
        )
    except ModelConfigurationError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


_ENDPOINT_ID = Query(
    None,
    description=(
        "The endpoint the metric is for. A target its settings rule out is refused, and one "
        "it hasn't reported recently gives a warning."
    ),
)


def _saved(metric: models.Metric, warnings: List[str]) -> schemas.MetricSaved:
    saved = schemas.MetricSaved.model_validate(metric)
    saved.warnings = warnings
    return saved


def _follow_saved_target(
    db: Session,
    organization_id: str,
    metric: Union[schemas.MetricCreate, schemas.MetricUpdate],
    stored: Optional[models.Metric] = None,
) -> None:
    """Point ``metric`` at the saved target it names by id or name, its config.target the
    saved definition plus its own pass rule. 422 for a name or id the project doesn't hold, or
    a target the metric's class can't take."""
    project_id = stored.project_id if stored else project_id_from_scope(db)
    try:
        follow_saved_target(db, organization_id, metric, project_id, stored)
    except (SavedTargetNotFound, ValueError) as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


def _check_code(
    db: Session,
    metric: Union[schemas.MetricCreate, schemas.MetricUpdate],
    organization_id: str,
    user_id: str,
    stored: Optional[models.Metric] = None,
) -> CodeCheck:
    """``check_code_on_save``, with a 422 for code that looks like an attack or can never run."""
    try:
        return check_code_on_save(db, metric, organization_id, user_id, stored)
    except CodeRefused as e:
        raise HTTPException(status_code=422, detail=str(e)) from e


def _checked_config(
    metric: schemas.MetricUpdate, stored: models.Metric
) -> Optional[Dict[str, Any]]:
    try:
        return check_updated_config(metric, stored)
    except (ValueError, TypeError, OverflowError) as e:
        raise HTTPException(status_code=422, detail=f"Invalid config: {e}") from e


_CHANGED_MEANWHILE = "Someone else changed this metric while it was being saved. Try again."


def _code_of(metric: models.Metric) -> Tuple[Optional[str], Any]:
    """What decides whether a metric runs code, and which."""
    return metric.class_name, (metric.config or {}).get(CODE_METRIC_CODE)


def _relabel_on_class_change(update: schemas.MetricUpdate, stored: models.Metric) -> None:
    """Make an update that turns a metric into code, or code into something else, carry what
    the new class needs, as a create would."""
    to_code = update.class_name == CODE_METRIC_CLASS
    if update.class_name is None or to_code == (stored.class_name == CODE_METRIC_CLASS):
        return
    if to_code:
        update.metric_type = MetricType.CUSTOM_CODE
        update.backend_type = update.backend_type or MetricBackendType.RHESIS
        # What CodeMetric always has: its code says pass or fail.
        update.score_type = ScoreType.NUMERIC
        update.min_score, update.max_score, update.threshold = 0.0, 1.0, 1.0
        update.threshold_operator = ThresholdOperator.GREATER_THAN_OR_EQUAL
        update.categories = update.passing_categories = None
        return
    if update.metric_type in (None, MetricType.CUSTOM_CODE):
        update.metric_type = MetricType.CUSTOM_PROMPT
    code_keys = (CODE_METRIC_CODE, MetricConfigKey.CODE_REVIEW.value)
    config = update.config if update.config is not None else stored.config or {}
    update.config = {key: value for key, value in config.items() if key not in code_keys}


def _lock_saved_target(db: Session, organization_id: str, saved_target_id: Any) -> None:
    try:
        resolve_saved_target(db, organization_id, saved_target_id, lock=True)
    except SavedTargetNotFound:
        pass  # Deleted since: the metric keeps its copy.


def _supported(metric: Any) -> Optional[List[str]]:
    return supported_target_values(
        metric.class_name,
        ground_truth_required=bool(metric.ground_truth_required),
        names=named_expectations(metric),
        evaluation_examples=metric.evaluation_examples,
        score_type=metric.score_type,
    )


def _criteria(metric: Any) -> List[Optional[str]]:
    return [metric.evaluation_prompt, metric.evaluation_steps]


def _endpoint_target_warnings(
    db: Session,
    endpoint_id,
    tenant_context,
    config,
    supported: Optional[List[str]],
    criteria: List[Optional[str]],
) -> List[str]:
    """422 for a target the endpoint can't give, or one coarser than the step the criteria
    read when the endpoint can't report that step; 404 for an endpoint the caller can't
    see."""
    organization_id, user_id = tenant_context
    target = (config or {}).get(MetricConfigKey.TARGET.value)
    try:
        return metric_target_warnings(
            db, endpoint_id, organization_id, user_id, target, supported, criteria
        )
    except TargetNotPossible as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e


@router.post("/", response_model=schemas.MetricSaved)
@handle_database_exceptions(
    entity_name="metric", custom_unique_message="Metric with this name already exists"
)
def create_metric(
    metric: schemas.MetricCreate,
    endpoint_id: Optional[UUID] = _ENDPOINT_ID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Create a new metric."""

    organization_id, user_id = tenant_context

    _refuse_decision_model_on_metric(db, metric.model_id, organization_id, metric.score_type)
    code = _check_code(db, metric, organization_id, user_id)
    _follow_saved_target(db, organization_id, metric)
    # Checked before the write, which stamps the metric with the request's project.
    warnings = [
        *target_key_warnings(db, organization_id, project_id_from_scope(db), metric.config),
        *_endpoint_target_warnings(
            db, endpoint_id, tenant_context, metric.config, _supported(metric), _criteria(metric)
        ),
    ]
    warnings += code.warnings
    code.keep_on(metric)

    try:
        # Set the current user as the owner if not specified
        if not metric.owner_id:
            metric.owner_id = current_user.id

        result = metric_crud.create_metric(
            db=db, metric=metric, organization_id=organization_id, user_id=user_id
        )
        return _saved(result, warnings)

    except Exception as e:
        logger.error(f"Error creating metric '{metric.name}': {e}", exc_info=True)
        raise


def metric_generation_model(
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
) -> BaseLLM:
    """The system generation model, gated on the org's MODEL_TOKENS quota.

    A dependency so a QuotaExceededError reaches the global 402 handler instead
    of the bare `except Exception` in @handle_database_exceptions.
    """
    organization_id, _ = tenant_context
    try:
        return resolve_default_hosted_model(
            get_model_settings().generation_model, db, organization_id
        )
    except (ValueError, ImportError) as e:
        # Same answer the handlers gave when the synthesizer built the model itself.
        raise internal_error(
            e,
            context="building the metric generation model",
            status_code=400,
            public_detail=(
                "The generation model could not be used. Check the model configured "
                "for your organization."
            ),
        ) from e


@router.post(
    "/generate",
    response_model=schemas.MetricSaved,
    dependencies=[per_user_rate_limit(GENERATION_RATE_LIMIT)],
)
@handle_database_exceptions(
    entity_name="metric",
    custom_unique_message="Metric with this name already exists",
)
def generate_metric(
    request: schemas.GenerateMetricRequest,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
    generation_model: BaseLLM = Depends(metric_generation_model),
):
    """Generate a metric from a natural-language prompt.

    An LLM produces all required metric fields (name, evaluation_prompt,
    score_type, thresholds, etc.) from the description. The resulting
    metric is persisted and returned. With ``endpoint_id``, the proposed target is one the
    endpoint reports; for one its settings rule out, no metric is created and the 422 says
    what to map.
    """
    from rhesis.sdk.metrics.synthesizer import GeneratedMetricRejected, MetricSynthesizer

    organization_id, user_id = tenant_context
    endpoint, report = None, None
    if request.endpoint_id is not None:
        try:
            endpoint = find_endpoint(db, request.endpoint_id, organization_id, user_id)
        except LookupError as e:
            raise HTTPException(status_code=404, detail=str(e)) from e
        report = full_endpoint_report(db, endpoint)

    try:
        synthesizer = MetricSynthesizer(model=generation_model)
        generated = synthesizer.generate(
            request.prompt, report=report.model_dump(mode="json") if report else None
        )
        # Without a proposed target, the metric gets its default one.
        metric_data, warnings = build_generated_metric(generated, endpoint, report)
        metric_data.metric_type = MetricType.CUSTOM_PROMPT
        metric_data.backend_type = MetricBackendType.CUSTOM
        if not metric_data.owner_id:
            metric_data.owner_id = current_user.id

        result = metric_crud.create_metric(
            db=db,
            metric=metric_data,
            organization_id=organization_id,
            user_id=user_id,
        )
        return _saved(result, warnings)
    except HTTPException:
        raise
    except SQLAlchemyError:
        # The decorator above turns a duplicate name into "Metric with this name
        # already exists"; catching it here would replace that with nothing.
        raise
    except GeneratedMetricRejected as e:
        # The model broke the save rules twice; asking again may well work.
        raise HTTPException(status_code=422, detail=f"{_REJECTED} {e}") from e
    except TargetNotPossible as e:
        raise HTTPException(status_code=422, detail=f"No metric was created. {e}") from e
    except ValidationError as e:
        # The generated fields did not fit MetricCreate. That is our prompt or
        # our schema, not the caller's request, so it gets a 500 and a traceback.
        raise internal_error(e, context="generating metric") from e
    except (ValueError, RuntimeError) as e:
        # Either the configured generation model could not be built (ValueError
        # from the SDK factory) or the model itself answered with an error
        # (RuntimeError from the synthesizer) -- both are the caller's to act on,
        # so the status stays 400 where the detail reaches them.
        raise internal_error(
            e,
            context="generating metric",
            status_code=400,
            public_detail=(
                "Failed to generate metric: the generation model could not be "
                "used. Check the model configured for your organization."
            ),
        ) from e
    except Exception as e:
        raise internal_error(e, context="generating metric") from e


_REJECTED = "The generation model's metric did not fit, even after one retry. Try again:"

_FRAMEWORK_READ_ONLY = "Framework metrics are read-only; their definition comes from the framework"
_FRAMEWORK_TARGET_ONLY = (
    "Framework metrics are read-only except their target; their definition comes from the "
    'framework. Send only config with the new target, such as {"config": {"target": '
    '{"on": "retrieval"}}}'
)


def _is_framework_metric(db_metric: models.Metric) -> bool:
    """A metric an evaluation framework (DeepEval, Ragas, Garak) defines, not the org."""
    backend_type = (getattr(db_metric.backend_type, "type_value", None) or "").lower()
    return bool(backend_type) and backend_type not in {
        MetricBackendType.RHESIS,
        MetricBackendType.CUSTOM,
    }


def _changes_only_target(update: schemas.MetricUpdate, db_metric: models.Metric) -> bool:
    """The target says where a metric is applied, not what it is, so a framework metric keeps it
    editable, like its tags, and the note kept with it."""
    target_fields = {"config", "saved_target_id", "saved_target_name"}
    if update.model_fields_set - target_fields or not update.model_fields_set:
        return False
    if update.config is None:
        return True
    target_keys = (MetricConfigKey.TARGET.value, MetricConfigKey.TARGET_NOTE.value)

    def settings(config: dict) -> dict:
        return {key: value for key, value in config.items() if key not in target_keys}

    return settings(update.config) == settings(db_metric.config or {})


@router.post(
    "/{metric_id}/improve",
    response_model=schemas.Metric,
    dependencies=[per_user_rate_limit(GENERATION_RATE_LIMIT)],
)
@handle_database_exceptions(
    entity_name="metric",
    custom_unique_message="Metric with this name already exists",
)
def improve_metric(
    metric_id: UUID,
    request: schemas.ImproveMetricRequest,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
    generation_model: BaseLLM = Depends(metric_generation_model),
):
    """Improve an existing metric using natural-language instructions.

    The LLM reads the current metric fields and the edit prompt, then
    returns updated fields. The metric is updated in place.
    """
    from rhesis.sdk.metrics.synthesizer import GeneratedMetricRejected, MetricSynthesizer

    organization_id, user_id = tenant_context

    db_metric = metric_crud.get_metric(db, metric_id=metric_id, organization_id=organization_id)
    if db_metric is None:
        raise HTTPException(status_code=404, detail="Metric not found")
    if _is_framework_metric(db_metric):
        raise HTTPException(status_code=403, detail=_FRAMEWORK_READ_ONLY)
    if db_metric.class_name == CODE_METRIC_CLASS:
        raise HTTPException(
            status_code=422,
            detail="This metric is Python code. Change its code instead of its criteria.",
        )
    refuse_metric_edit(db, db_metric, organization_id)

    try:
        existing = {
            "name": db_metric.name,
            "description": db_metric.description,
            "evaluation_prompt": db_metric.evaluation_prompt,
            "evaluation_steps": db_metric.evaluation_steps,
            "reasoning": db_metric.reasoning,
            "explanation": db_metric.explanation,
            "score_type": (
                db_metric.score_type.value
                if hasattr(db_metric.score_type, "value")
                else db_metric.score_type
            ),
            "min_score": db_metric.min_score,
            "max_score": db_metric.max_score,
            "threshold": db_metric.threshold,
            "threshold_operator": (
                db_metric.threshold_operator.value
                if hasattr(db_metric.threshold_operator, "value")
                else db_metric.threshold_operator
            ),
            "categories": db_metric.categories,
            "passing_categories": db_metric.passing_categories,
            "target": ((db_metric.config or {}).get("target") or {}).get("on"),
        }

        synthesizer = MetricSynthesizer(model=generation_model)
        improved = synthesizer.improve(existing, request.prompt)
        # The model chooses only between a turn and the conversation; any other target stays.
        target = improved.pop("target", None)
        # A metric that follows a saved target takes its target from it.
        follows = db_metric.saved_target_id is not None
        if target and not follows and existing["target"] in (None, "turn", "conversation"):
            if target != existing["target"]:
                improved["config"] = {**(db_metric.config or {}), "target": {"on": target}}

        update_data = schemas.MetricUpdate(**improved)
        result = metric_crud.update_metric(
            db=db,
            metric_id=metric_id,
            metric=update_data,
            organization_id=organization_id,
            user_id=user_id,
        )
        return result
    except HTTPException:
        raise
    except SQLAlchemyError:
        raise
    except GeneratedMetricRejected as e:
        raise HTTPException(status_code=422, detail=f"{_REJECTED} {e}") from e
    except ValidationError as e:
        raise internal_error(e, context=f"improving metric {metric_id}") from e
    except (ValueError, RuntimeError) as e:
        # See generate_metric above for why these two are the caller's fault.
        raise internal_error(
            e,
            context=f"improving metric {metric_id}",
            status_code=400,
            public_detail=(
                "Failed to improve metric: the generation model could not be "
                "used. Check the model configured for your organization."
            ),
        ) from e
    except Exception as e:
        raise internal_error(e, context=f"improving metric {metric_id}") from e


@router.get("/targets", response_model=schemas.TargetChoices)
def read_metric_targets(current_user: User = Depends(require_current_user_or_token)):
    """Every target a metric can have, in the order an editor offers them, the operators and
    special fields a condition takes, and what ``read`` may name. Which targets a given metric
    can take is its ``supported_targets``."""
    try:
        from rhesis.sdk.metrics.conditions import (
            CONDITION_OPS,
            SPECIAL_FIELDS,
            ValueType,
            value_type,
        )
        from rhesis.sdk.metrics.targets import EVENT_READER, READER_LABELS, READERS, TARGETS
    except ImportError:  # a core install, which runs no metric
        return schemas.TargetChoices()

    return schemas.TargetChoices(
        targets=[
            schemas.TargetChoice(
                on=kind.value,
                label=preset.label,
                description=preset.description,
                per_span=preset.span_kind is not None,
                span_kind=preset.span_kind,
                noun=preset.noun[0] or None,
                noun_plural=preset.noun[1] or None,
            )
            for kind, preset in TARGETS.items()
        ],
        operators=[
            schemas.ConditionOperatorChoice(
                op=op.value,
                takes_value=value_type(op) is not ValueType.NONE,
                value_type=value_type(op).value,
            )
            for op in CONDITION_OPS
        ],
        special_fields=[
            schemas.SpecialFieldChoice(field=field.value, label=label)
            for field, label in SPECIAL_FIELDS.items()
        ],
        readers=[
            schemas.ReaderChoice(reader=reader.value, label=READER_LABELS.get(reader, reader.value))
            for reader in READERS
        ],
        event_prefix=EVENT_READER,
    )


@router.post(
    "/targets/preview",
    response_model=schemas.TargetPreview,
    **capability(Permission.Telemetry.READ),
)
def preview_metric_target(
    body: schemas.TargetPreviewRequest,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """What a target picks in the project's latest traces, matched as evaluation matches it:
    how many traces it applies to, how many units a metric would run on, and a few of them.
    With ``metric_id`` or a draft ``metric``, also an estimate of the model calls, tokens and
    cost of judging those traces with it; without a ``target``, a saved metric's own target
    is previewed. It reads traces and changes nothing, so it needs only read access to them,
    and to metrics when it names a saved one."""
    try:
        from rhesis.backend.app.services.telemetry import target_estimate, target_preview  # noqa: F401
    except ImportError as e:  # a core install, which runs no metric
        raise HTTPException(status_code=501, detail="Targets need the metrics SDK") from e

    organization_id, user_id = tenant_context
    # Access first, so a project the caller can't see says nothing about a metric id.
    project_id = project_with_traces(request, current_user, body.project_id, db)
    try:
        with preview_slot(str(current_user.id)):
            return _preview(body, request, current_user, db, organization_id, user_id, project_id)
    except PreviewBusy:
        raise HTTPException(
            status_code=429,
            detail="Too many previews at once; try again in a moment",
            headers={"Retry-After": "1"},
        ) from None


@router.post(
    "/targets/words",
    response_model=List[schemas.TargetWords],
    **capability(Permission.Telemetry.READ),
)
def word_metric_targets(
    body: schemas.TargetWordsRequest,
    current_user: User = Depends(require_current_user_or_token),
):
    """Each target in words, in the order asked: what a metric with it judges, its pass rule
    as a sentence, and a name for it if it is saved. The words come from the target alone, so
    this reads no traces and no database, and an editor can ask for the choices it offers
    before anyone picks one. 422 says what is wrong with the first target it cannot read."""
    return [_target_words(_preview_target(target, missing=_NULL_TARGET)) for target in body.targets]


def _target_words(target: Any) -> schemas.TargetWords:
    """``target`` in words, as a preview words it."""
    return schemas.TargetWords(
        # The pass rule comes on its own, so the app says it once.
        target_summary=target.describe(pass_rule=False),
        target_summary_short=target.describe(short=True, pass_rule=False),
        pass_rule_summary=target.describe_pass_rule(),
        suggested_name=target.suggested_name(),
    )


_NOTHING_TO_READ = (
    "There are no recent traces to read the description against. Send traces from the "
    "endpoint, or build the target yourself."
)
_DESCRIPTION_REJECTED = (
    "The generation model's reading did not fit, even after one retry. Try again:"
)
_DESCRIPTION_MODEL_UNREACHABLE = (
    "The generation model could not be reached to read the description. Try again in a moment."
)
_DESCRIPTION_MODEL_FAILED = (
    "Failed to read the description: the generation model could not be used. Check the model "
    "configured for your organization."
)


@router.post(
    "/targets/describe",
    response_model=schemas.TargetDescription,
    dependencies=[per_user_rate_limit(GENERATION_RATE_LIMIT)],
    **capability(Permission.Telemetry.READ),
)
def describe_metric_target(
    body: schemas.TargetDescribeRequest,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """A target read from a description ("every refund the billing agent makes, except
    internal test chats"), against what the project's latest traces carry (with
    ``endpoint_id``, that endpoint's). The generation model sees the attribute catalogue of
    those traces; every condition it writes is checked against it, and a phrase whose key or
    value no judged span carries is returned in ``not_mapped`` with the reason, never kept.
    Each phrase read says how many traces it finds, and the preview shows what the whole
    target picks. Nothing is saved: the target goes into a metric like any other."""
    try:
        from rhesis.backend.app.services.telemetry.target_description import describe_target
        from rhesis.sdk.metrics.target_description import DescriptionRejected, NoTracesToRead
    except ImportError as e:  # a core install, which runs no metric
        raise HTTPException(status_code=501, detail="Targets need the metrics SDK") from e

    organization_id, user_id = tenant_context
    project_id = project_with_traces(request, current_user, body.project_id, db)
    # It spends the org's model tokens, so it takes someone who may write metrics.
    require_metric_write(request, current_user, project_id, db)
    try:
        model = resolve_model(db, current_user, "generation")
        return describe_target(db, model, organization_id, user_id, project_id, body)
    except NoTracesToRead as e:
        raise HTTPException(status_code=422, detail=_NOTHING_TO_READ) from e
    except DescriptionRejected as e:
        raise HTTPException(status_code=422, detail=f"{_DESCRIPTION_REJECTED} {e}") from e
    except ModelConfigurationError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except (ValueError, RuntimeError) as e:
        raise internal_error(
            e,
            context="describing a metric target",
            status_code=400,
            public_detail=_DESCRIPTION_MODEL_FAILED,
        ) from e
    except QuotaExceededError:
        raise
    except Exception as e:
        # A provider that can't be reached, say: masked, and worth trying again.
        raise internal_error(
            e,
            context="describing a metric target",
            status_code=502,
            public_detail=_DESCRIPTION_MODEL_UNREACHABLE,
        ) from e


def _preview(
    body: schemas.TargetPreviewRequest,
    request: Request,
    current_user: User,
    db: Session,
    organization_id: str,
    user_id: str,
    project_id: str,
) -> schemas.TargetPreview:
    from rhesis.backend.app.services.telemetry import target_estimate
    from rhesis.backend.app.services.telemetry.target_preview import preview_target

    with temporary_project_scope(db, organization_id, user_id, project_id):
        subject, target = _preview_subject(body, request, current_user, db, organization_id)
        metric = (
            target_estimate.estimated_metric(db, current_user, organization_id, project_id, subject)
            if subject is not None
            else None
        )
        return preview_target(
            db, project_id, target, body.traces, metric, organization_id, body.endpoint_id
        )


def _preview_subject(
    body: schemas.TargetPreviewRequest,
    request: Request,
    current_user: User,
    db: Session,
    organization_id: str,
) -> Tuple[Any, Any]:
    """The metric a preview estimates (None without one) and the target to preview: the one
    sent, else the saved metric's own. 403 without ``metric:read`` for a saved metric, 404
    for one the caller can't see, 422 for a target the metric can't take."""
    from rhesis.backend.app.services.telemetry import target_estimate

    if body.metric_id is not None:
        _require_metric_read(request, current_user, str(body.project_id), db)
    try:
        subject = target_estimate.load_subject(
            db, current_user, organization_id, body.metric_id, body.metric
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e)) from e
    stored = subject.target if subject else None
    target = _preview_target(body.target if body.target is not None else stored)
    if subject is not None:
        try:
            target_estimate.check_subject_target(subject, target)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
    return subject, target


def project_with_traces(request: Request, current_user: User, project_id: Any, db: Session) -> str:
    """The project a body names, once the caller may read its traces: the route's own check is
    on the project of the request, which can be another one."""
    project = assert_project_access(request, current_user, str(project_id), db=db)
    permission = Permission.Telemetry.READ
    principal = resolve_principal_from_request(current_user, request)
    if not authorize(principal, permission, project_id=UUID(project), db=db):
        raise denial(
            permission,
            request,
            current_user,
            f"Missing permission {permission}",
            project_id=UUID(project),
            headers={"X-Accepted-Permissions": str(permission)},
        )
    return project


def require_metric_write(request: Request, current_user: User, project_id: str, db: Session):
    """403, audited, unless the caller may create or update metrics."""
    principal = resolve_principal_from_request(current_user, request)
    allowed = (Permission.Metric.CREATE, Permission.Metric.UPDATE)
    if any(authorize(principal, p, project_id=UUID(project_id), db=db) for p in allowed):
        return
    raise denial(
        Permission.Metric.CREATE,
        request,
        current_user,
        f"Missing permission {Permission.Metric.CREATE}",
        project_id=UUID(project_id),
        headers={"X-Accepted-Permissions": ", ".join(str(p) for p in allowed)},
    )


def _require_metric_read(request: Request, current_user: User, project_id: str, db: Session):
    """403, audited, unless the caller may read metrics: an estimate of a saved metric shows
    its target, model and prompt size."""
    principal = resolve_principal_from_request(current_user, request)
    permission = Permission.Metric.READ
    if not authorize(principal, permission, project_id=UUID(project_id), db=db):
        raise denial(
            permission,
            request,
            current_user,
            f"Missing permission {permission}",
            project_id=UUID(project_id),
            headers={"X-Accepted-Permissions": str(permission)},
        )


_NO_TARGET = "The metric has no target; send one"
_NULL_TARGET = "Invalid target: null; send a target or a preset's name"


def _preview_target(value: Any, missing: str = _NO_TARGET) -> Any:
    """The SDK ``Target`` to preview; 422 naming what is wrong with it, or ``missing``."""
    if value is None:
        raise HTTPException(status_code=422, detail=missing)
    try:
        return read_target(value)
    except ImportError as e:  # a core install, which runs no metric
        raise HTTPException(status_code=501, detail="Targets need the metrics SDK") from e
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e)) from e
    except (TypeError, OverflowError, RecursionError) as e:  # read_target turns these too
        raise HTTPException(status_code=422, detail=f"Invalid target: {e}") from e


@router.get(
    "/targets/availability",
    response_model=TargetAvailabilityReport,
    **capability(Permission.Telemetry.READ),
)
def read_target_availability(
    request: Request,
    project_id: UUID = Query(..., description="The project whose endpoints are listed"),
    target: str = Query(
        ...,
        description=(
            "A metric target as JSON, as stored in a metric's config.target, or a preset's name"
        ),
    ),
    days: int = Query(DEFAULT_REPORT_DAYS, ge=1, le=MAX_REPORT_DAYS),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Which of the project's endpoints (at most 20, by name) give ``target`` something to
    judge: ``not_possible`` when its settings rule the target out, else ``seen`` or
    ``not_seen`` in its newest traces of the last ``days`` days, with how to get it. A
    target is matched as evaluation matches it, conditions included. It reads traces and
    changes nothing."""
    try:
        from rhesis.backend.app.services.target_availability import project_target_availability
    except ImportError as e:  # a core install, which runs no metric
        raise HTTPException(status_code=501, detail="Targets need the metrics SDK") from e
    parsed = _preview_target(_target_json(target), missing=_NULL_TARGET)
    organization_id, user_id = tenant_context
    project = assert_project_access(request, current_user, str(project_id), db=db)
    with temporary_project_scope(db, organization_id, user_id, project):
        return project_target_availability(
            db, UUID(str(organization_id)), UUID(project), parsed, days
        )


def _target_json(raw: str) -> Any:
    """The ``target`` query parameter: JSON, or a preset's name as it is."""
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return raw


@router.get("/", response_model=list[schemas.MetricDetail])
@with_count_header(model=models.Metric, extra_filter=metric_crud.metric_list_filter())
def read_metrics(
    response: Response,
    skip: int = 0,
    limit: int = 20,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = Query(None, alias="$filter", description="OData filter expression"),
    select: str | None = Query(
        None,
        alias="$select",
        description="Comma-separated list of fields to return",
    ),
    target: str | None = Query(
        None,
        description="Comma-separated targets to filter by, such as turn,conversation",
    ),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get all metrics with their related objects"""
    organization_id, user_id = tenant_context
    results = metric_crud.get_metrics(
        db,
        skip=skip,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
        filter=filter,
        target=target,
        organization_id=organization_id,
        user_id=user_id,
    )

    # The @with_count_header decorator computes a count using only the OData
    # $filter.  When target is also active, override the header with an
    # accurate count that includes the JSONB filter.
    if target:
        from rhesis.backend.app.utils.crud_utils import count_items

        response.headers["X-Total-Count"] = str(
            count_items(
                db,
                models.Metric,
                filter,
                organization_id,
                user_id,
                extra_filter=metric_crud.metric_list_filter(target),
            )
        )

    attach_tuning_case_counts(db, results, organization_id)
    attach_kept_in_file(db, results, organization_id)

    return results


@router.get("/for-target", response_model=list[schemas.MetricDetail])
def read_metrics_for_target(
    on: str = Query(..., description="The target kind, such as tool_call"),
    search: str | None = Query(None, description="Text the metric's name holds, any case"),
    limit: int = Query(50, ge=1, le=100),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Metrics to give a target of kind ``on``: those that can judge it first, then the
    rest, each by name."""
    organization_id, user_id = tenant_context
    metrics = metrics_for_target(
        db,
        on,
        search=search,
        limit=limit,
        organization_id=organization_id,
        user_id=user_id,
    )
    return attach_kept_in_file(db, metrics, organization_id)


@router.get("/{metric_id}", response_model=schemas.MetricDetail)
def read_metric(
    metric_id: UUID,
    request: Request,
    target_warnings: bool = Query(
        False,
        description=(
            "Also warn of attribute keys the target reads that no recent span carries. It "
            "reads recent spans, so it needs read access to traces."
        ),
    ),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get a specific metric by ID with its related objects; with ``target_warnings``, also
    the attribute keys its target reads that no recent span carries."""
    organization_id, user_id = tenant_context
    db_metric = metric_crud.get_metric(db, metric_id, organization_id, user_id)
    if db_metric is None:
        raise HTTPException(status_code=404, detail="Metric not found")
    attach_kept_in_file(db, [db_metric], organization_id)
    detail = schemas.MetricDetail.model_validate(db_metric)
    if target_warnings and _may_read_traces(request, current_user, db_metric.project_id, db):
        detail.target_warnings = target_key_warnings(
            db, organization_id, db_metric.project_id, db_metric.config
        )
    return detail


def _may_read_traces(request: Request, current_user: User, project_id: Any, db: Session) -> bool:
    """Whether the caller may read the project's traces, which the key warnings describe."""
    if project_id is None:
        return False
    principal = resolve_principal_from_request(current_user, request)
    return authorize(principal, Permission.Telemetry.READ, project_id=UUID(str(project_id)), db=db)


@router.put("/{metric_id}", response_model=schemas.MetricSaved)
@handle_database_exceptions(
    entity_name="metric", custom_unique_message="Metric with this name already exists"
)
def update_metric(
    metric_id: UUID,
    metric: schemas.MetricUpdate,
    endpoint_id: Optional[UUID] = _ENDPOINT_ID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Update a metric"""
    organization_id, user_id = tenant_context
    db_metric = metric_crud.get_metric(db, metric_id=metric_id, organization_id=organization_id)
    if db_metric is None:
        raise HTTPException(status_code=404, detail="Metric not found")
    refuse_metric_edit(db, db_metric, organization_id)
    if _is_framework_metric(db_metric) and not _changes_only_target(metric, db_metric):
        raise HTTPException(status_code=403, detail=_FRAMEWORK_TARGET_ONLY)
    if metric.config is not None:
        # Again below, once the target is locked. Now, so that code that can't run isn't reviewed.
        _checked_config(metric, db_metric)
    checked = _code_of(db_metric)
    code = _check_code(db, metric, organization_id, user_id, db_metric)
    if db_metric.saved_target_id is not None:
        # Locked before anything reads the metric's copy, and that copy read again, so
        # an edit to the saved target can't slip in between.
        _lock_saved_target(db, organization_id, db_metric.saved_target_id)
        db.refresh(db_metric)
    if metric.class_name is not None or metric.config is not None:
        # Two updates that are each harmless could together store code nobody checked.
        db.refresh(db_metric, with_for_update={"of": models.Metric})
        if _code_of(db_metric) != checked:
            raise HTTPException(status_code=409, detail=_CHANGED_MEANWHILE)

    # An explicit null model_id puts the metric back on the default model.
    _refuse_decision_model_on_metric(
        db,
        metric.model_id if "model_id" in metric.model_fields_set else db_metric.model_id,
        organization_id,
        metric.score_type or db_metric.score_type,
    )
    if metric.config is not None:
        metric.config = _checked_config(metric, db_metric)
    else:
        try:
            check_updated_names(metric, db_metric)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
    _relabel_on_class_change(metric, db_metric)
    try:
        check_updated_score_fields(metric, db_metric)
    except ValueError as e:
        raise HTTPException(status_code=422, detail=f"Invalid score fields: {e}") from e
    detaching = "saved_target_id" in metric.model_fields_set and metric.saved_target_id is None
    if metric.saved_target_id is not None or metric.saved_target_name:
        _follow_saved_target(db, organization_id, metric, db_metric)
    else:
        try:
            refuse_diverging_target(db_metric, metric.config, detaching)
        except ValueError as e:
            raise HTTPException(status_code=422, detail=str(e)) from e
    config = metric.config if metric.config is not None else db_metric.config
    warnings = [
        *target_key_warnings(db, organization_id, db_metric.project_id, metric.config),
        *_endpoint_target_warnings(
            db,
            endpoint_id,
            tenant_context,
            config,
            _supported(db_metric),
            # Only an update to the criteria or the target is checked against them.
            [
                metric.evaluation_prompt
                if metric.evaluation_prompt is not None
                else db_metric.evaluation_prompt,
                metric.evaluation_steps
                if metric.evaluation_steps is not None
                else db_metric.evaluation_steps,
            ]
            if metric.config is not None
            or metric.evaluation_prompt is not None
            or metric.evaluation_steps is not None
            else [],
        ),
    ]
    warnings += code.warnings
    code.keep_on(metric)

    result = metric_crud.update_metric(
        db=db, metric_id=metric_id, metric=metric, organization_id=organization_id, user_id=user_id
    )
    return _saved(result, warnings)


@router.delete("/{metric_id}", response_model=schemas.Metric)
def delete_metric(
    metric_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Delete a metric"""
    organization_id, user_id = tenant_context
    db_metric = metric_crud.get_metric(db, metric_id=metric_id, organization_id=organization_id)
    if db_metric is None:
        raise HTTPException(status_code=404, detail="Metric not found")
    refuse_metric_edit(db, db_metric, organization_id)

    return metric_crud.delete_metric(
        db=db, metric_id=metric_id, organization_id=organization_id, user_id=user_id
    )


@router.post("/{metric_id}/requirements/{requirement_id}")
def add_requirement_to_metric(
    metric_id: UUID,
    requirement_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Add a requirement to a metric"""
    organization_id, user_id = tenant_context
    # Check if the metric exists
    db_metric = metric_crud.get_metric(db, metric_id=metric_id, organization_id=organization_id)
    if db_metric is None:
        raise HTTPException(status_code=404, detail="Metric not found")

    try:
        added = metric_crud.add_requirement_to_metric(
            db=db,
            metric_id=metric_id,
            requirement_id=requirement_id,
            user_id=current_user.id,
            organization_id=organization_id,
        )
        if added:
            return {"status": "success", "message": "Requirement added to metric"}
        return {"status": "success", "message": "Requirement was already associated with metric"}
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.delete("/{metric_id}/requirements/{requirement_id}")
def remove_requirement_from_metric(
    metric_id: UUID,
    requirement_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Remove a requirement from a metric"""
    organization_id, user_id = tenant_context
    refuse_requirement_metric_removal(db, requirement_id, metric_id, organization_id)
    try:
        removed = metric_crud.remove_requirement_from_metric(
            db=db,
            metric_id=metric_id,
            requirement_id=requirement_id,
            organization_id=organization_id,
        )
        if removed:
            return {"status": "success", "message": "Requirement removed from metric"}
        raise HTTPException(status_code=404, detail="Requirement was not associated with metric")
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.get("/{metric_id}/requirements/", response_model=List[schemas.RequirementDetail])
@with_count_header(model=models.Requirement)
def read_metric_requirements(
    response: Response,
    metric_id: UUID,
    skip: int = 0,
    limit: int = 100,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = Query(None, alias="$filter", description="OData filter expression"),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),  # SECURITY: Extract tenant context
    current_user: User = Depends(require_current_user_or_token),
    organization_id: str | None = None,  # For with_count_header decorator
    user_id: str | None = None,  # For with_count_header decorator
):
    """Get all requirements associated with a metric"""
    try:
        organization_id, user_id = tenant_context  # SECURITY: Get tenant context
        requirements = metric_crud.get_metric_requirements(
            db,
            metric_id=metric_id,
            organization_id=organization_id,  # SECURITY: Pass organization_id for filtering
            skip=skip,
            limit=limit,
            sort_by=sort_by,
            sort_order=sort_order,
            filter=filter,
        )
        attach_file_of_requirements(db, requirements, organization_id)
        return requirements
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))
