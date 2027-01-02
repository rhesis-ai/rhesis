import logging
import uuid
from typing import Optional
from uuid import UUID

from fastapi import Depends, HTTPException, Query, Request, Response
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.auth.capabilities import Permission, capability
from rhesis.backend.app.auth.feature_gates import require_embeddings_enabled
from rhesis.backend.app.auth.principal import resolve_principal_from_request
from rhesis.backend.app.auth.quota_gates import require_job_capacity, require_quota
from rhesis.backend.app.auth.rbac import authorize, denial, project_id_from_scope
from rhesis.backend.app.auth.user_utils import require_current_user_or_token
from rhesis.backend.app.constants import TestSetMetricSource
from rhesis.backend.app.crud import metric as metric_crud
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.dependencies import (
    get_project_context,
    get_tenant_context,
    get_tenant_db_session,
    per_user_rate_limit,
)
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.test_set import TestSet
from rhesis.backend.app.models.user import User
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.quota.enforcement import reserve_quota
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.schemas import services as services_schemas
from rhesis.backend.app.schemas.base import MAX_BULK_ITEMS
from rhesis.backend.app.schemas.embedding import (
    EmbeddingGraphComputeResponse,
    EmbeddingGraphGetResponse,
    EmbeddingGraphPendingResponse,
    EmbeddingGraphReadyResponse,
    Scatter2DGraph,
)
from rhesis.backend.app.services import test_set_sync
from rhesis.backend.app.services.audit_events import record_audit_event
from rhesis.backend.app.services.generation import requirement_descriptions_in_project
from rhesis.backend.app.services.kept_in_file import attach_kept_in_file, refuse_test_set_edit
from rhesis.backend.app.services.prompt import get_prompts_for_test_set, prompts_to_csv
from rhesis.backend.app.services.run_metrics import run_metric_entries
from rhesis.backend.app.services.test import (
    create_test_set_associations,
    remove_test_set_associations,
)
from rhesis.backend.app.services.test_set import (
    bulk_create_test_set,
    create_pending_test_set,
    execute_test_set_on_endpoint,
    update_test_set_attributes,
)
from rhesis.backend.app.utils.content_disposition import attachment_disposition
from rhesis.backend.app.utils.database_exceptions import handle_database_exceptions
from rhesis.backend.app.utils.decorators import with_count_header
from rhesis.backend.app.utils.execution_validation import (
    handle_execution_error,
    validate_generation_model,
)
from rhesis.backend.app.utils.rate_limit import (
    EXECUTION_RATE_LIMIT,
    GENERATION_RATE_LIMIT,
)
from rhesis.backend.events.audit_actions import audit_action
from rhesis.backend.jobs import launch_job
from rhesis.backend.jobs.embedding.graph import compute_test_set_graph_task
from rhesis.backend.jobs.test_set import generate_and_save_test_set

logger = logging.getLogger(__name__)

router = RhesisRouter(
    prefix="/test_sets",
    tags=["test_sets"],
    responses={404: {"description": "Not found the page"}},
    resource="test_set",
)


class TestSetGenerationResponse(BaseModel):
    """Response for test set generation task."""

    task_id: str
    test_set_id: str
    message: str
    estimated_tests: int


def resolve_test_set_or_raise(
    identifier: str, db: Session, organization_id: str | None = None
) -> TestSet:
    """
    Helper function to resolve a test set by identifier and raise 404 if not found.

    Args:
        identifier: The test set identifier (UUID, nano_id, or slug)
        db: The database session
        organization_id: Organization ID for filtering

    Returns:
        The resolved TestSet

    Raises:
        HTTPException: 404 error if test set is not found
    """
    db_test_set = test_set_crud.resolve_test_set(identifier, db, organization_id)
    if db_test_set is None:
        raise HTTPException(status_code=404, detail="Test Set not found with provided identifier")
    # A metric's tuning test set is reachable only through its metric. Hiding it
    # from the list is not enough on its own -- the identifier would still be a
    # working handle to it.
    if db_test_set.metric_id is not None:
        raise HTTPException(status_code=404, detail="Test Set not found with provided identifier")
    return db_test_set


@router.post(
    "/generate",
    response_model=TestSetGenerationResponse,
    **capability(Permission.TestSet.GENERATE),
    dependencies=[per_user_rate_limit(GENERATION_RATE_LIMIT)],
)
def generate_test_set(
    request: services_schemas.TestSetGenerationRequest,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
    scoped_project_id: Optional[str] = Depends(get_project_context),
    _validate_model=Depends(validate_generation_model),
    _quota_gate: Organization = Depends(require_quota(QuotaResource.TEST_GENERATION)),
    _job_capacity: None = Depends(require_job_capacity),
):
    """
    Generate test set using ConfigSynthesizer.

    - Small requests (num_tests ≤ 10): Could run synchronously (currently all async)
    - Large requests (num_tests > 10): Run as background task

    Args:
        request: Unified generation request with config, num_tests, sources
        db: Database session
        current_user: Current authenticated user
        scoped_project_id: Project resolved from the request scope, used when
            the body omits project_id

    Returns:
        Task information including task ID and estimated test count
    """
    # The dependency checks one unit; this claims the whole request, before the
    # pending test set exists, and the job settles it with what it generated.
    reservation = reserve_quota(
        db, str(_quota_gate.id), _quota_gate, QuotaResource.TEST_GENERATION, request.num_tests
    )
    launched = False
    try:
        try:
            # config.requirements and name are enforced by TestSetGenerationRequest,
            # so they arrive non-empty and already stripped.
            name = request.name

            # Callers that already scope the request (the X-Project-Id header, or a
            # project-bound API token) need not repeat the project in the body.
            project_id = str(request.project_id) if request.project_id else scoped_project_id
            if not project_id:
                raise HTTPException(
                    status_code=400,
                    detail=(
                        "A project_id is required to generate a test set. "
                        "Send it in the request body or scope the request with "
                        "the X-Project-Id header."
                    ),
                )

            # Resolve TestSetType for the pending row
            from rhesis.backend.app.constants import TestSetType as TestSetTypeEnum

            resolved_type = request.test_type or TestSetTypeEnum.SINGLE_TURN
            # The Celery task and its downstream synthesizers expect the plain string.
            test_type = resolved_type.value

            # Pre-create a placeholder task_id so we can stamp the test set before launching
            import uuid as _uuid

            placeholder_task_id = str(_uuid.uuid4())

            # Create the empty TestSet row up front so the frontend can redirect immediately
            db_test_set = create_pending_test_set(
                db=db,
                name=name,
                organization_id=str(current_user.organization_id),
                user_id=str(current_user.id),
                project_id=project_id,
                task_id=placeholder_task_id,
                requested_tests=request.num_tests,
                test_type=resolved_type,
                description=request.description,
            )
            db.commit()

            # Read here, under the test set's project: the job's session has no project
            # bound when the project came in the body, and RLS would hide project rows.
            descriptions = requirement_descriptions_in_project(
                db,
                str(current_user.organization_id),
                str(current_user.id),
                project_id,
                request.config.requirements,
            )

            # Launch background task with the pre-created test_set_id.
            # If launch fails (broker down, serialisation error, etc.) mark the row
            # as failed immediately so it never stays stuck at 'in_progress'.
            try:
                task_result = launch_job(
                    generate_and_save_test_set,
                    current_user=current_user,
                    db=db,
                    celery_task_id=placeholder_task_id,
                    entity_type="TestSet",
                    entity_id=str(db_test_set.id),
                    config={
                        **request.config.model_dump(),
                        "requirement_descriptions": descriptions,
                    },
                    num_tests=request.num_tests,
                    batch_size=request.batch_size,
                    sources=[s.model_dump() for s in request.sources] if request.sources else None,
                    name=name,
                    test_type=test_type,
                    model_id=str(request.model_id) if request.model_id else None,
                    test_set_id=str(db_test_set.id),
                    quota_reservation=reservation.to_wire(),
                )
                launched = True
            except Exception as launch_err:
                logger.error(
                    "Failed to launch test set generation task; marking TestSet as failed",
                    extra={
                        "test_set_id": str(db_test_set.id),
                        "error": str(launch_err),
                    },
                )
                # Refresh the row so we can safely mutate it after the previous commit.
                db.refresh(db_test_set)
                attrs = dict(db_test_set.attributes or {})
                metadata = dict(attrs.get("metadata", {}))
                generation = dict(metadata.get("generation", {}))
                generation["status"] = "failed"
                # GET /test_sets/{id} returns this verbatim, so it says no more than the
                # response does -- a broker error carries the connection string with it.
                generation["error"] = "Failed to start test set generation."
                metadata["generation"] = generation
                attrs["metadata"] = metadata
                db_test_set.attributes = attrs
                db.commit()
                raise handle_execution_error(
                    launch_err, operation="launch test set generation task", purpose="generation"
                )

            logger.info(
                "Test set generation task launched",
                extra={
                    "task_id": task_result.id,
                    "test_set_id": str(db_test_set.id),
                    "user_id": current_user.id,
                    "organization_id": current_user.organization_id,
                    "num_tests": request.num_tests,
                },
            )

            return TestSetGenerationResponse(
                task_id=task_result.id,
                test_set_id=str(db_test_set.id),
                message=f"Test set generation started. "
                f"You will be notified when {request.num_tests} tests are ready.",
                estimated_tests=request.num_tests,
            )

        except HTTPException:
            raise
        except Exception as e:
            http_exception = handle_execution_error(
                e, operation="generate test set", purpose="generation"
            )
            raise http_exception
    except BaseException:
        # Settles once: a job that did launch owns the claim from here.
        if not launched:
            reservation.settle(db, 0)
        raise


@router.post("/bulk", response_model=schemas.TestSetBulkResponse)
@handle_database_exceptions(
    entity_name="test set", custom_unique_message="Test set with this name already exists"
)
def create_test_set_bulk(
    test_set_data: schemas.TestSetBulkCreate,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Create a test set with multiple tests in a single operation.

    The input format should be:
    {
        "name": "Test Set Name",
        "description": "Optional description",
        "short_description": "Optional short description",
        "tests": [
            {
                "prompt": {
                    "content": "Prompt text",
                    "language_code": "en",
                    "expected_response": "Optional expected response text"
                },
                "requirement": "Requirement name",
                "category": "Category name",
                "topic": "Topic name",
                "test_configuration": {}  # Optional test configuration,
                "metadata": {
                    "sources": [
                        {
                            "source": "doc1.pdf",
                            "name": "Document Name",
                            "description": "Document description",
                            "content": "Document content used for this test"
                        }
                    ],
                    "generated_by": "DocumentSynthesizer",
                    "context_index": 0,
                    "context_length": 1500
                }
            }
        ]
    }

    Notes:
    - demographic and dimension fields are accepted but ignored (dimension/demographic
      tables were removed)
    - expected_response is an optional field to specify the expected model response
    - at most 10,000 tests per request
    """
    # Checked here, not on the schema: server-side imports (Garak) build larger sets.
    if len(test_set_data.tests) > MAX_BULK_ITEMS:
        raise HTTPException(status_code=422, detail=f"At most {MAX_BULK_ITEMS} tests per request")
    # Extract test_set_type from request if provided
    test_set_type = None
    if test_set_data.test_set_type:
        from rhesis.backend.app.constants import TestSetType

        test_set_type = TestSetType.from_string(test_set_data.test_set_type)

    test_set = bulk_create_test_set(
        db=db,
        test_set_data=test_set_data,
        organization_id=str(current_user.organization_id),
        user_id=str(current_user.id),
        test_set_type=test_set_type,
    )

    # Count what landed, not what was sent: deduplication and a truncated
    # request both make those differ, and the caller has no other way to tell.
    # The generated attributes already counted the tests, so reuse that number
    # rather than counting again -- two counts in one response can disagree.
    response = schemas.TestSetBulkResponse.model_validate(test_set)
    counted = ((test_set.attributes or {}).get("metadata") or {}).get("total_tests")
    response.total_tests = counted if isinstance(counted, int) else len(test_set.tests)
    return response


def _require_sync_permissions(
    request: Request, user: User, db: Session, project_id: UUID, data: schemas.TestSetSync
) -> None:
    """403, audited, unless the caller may also do what a sync does beside creating."""
    needed = [Permission.TestSet.UPDATE]
    metrics = [*data.metrics, *(metric for r in data.requirements for metric in r.metrics)]
    if any(not isinstance(metric, str) for metric in metrics):
        needed.append(Permission.Metric.CREATE)
    if data.requirements:
        needed.append(Permission.Requirement.UPDATE)
    principal = resolve_principal_from_request(user, request)
    for permission in needed:
        if not authorize(principal, permission, project_id=project_id, db=db):
            detail = f"Syncing this test set needs {permission}"
            raise denial(permission, request, user, detail, project_id=project_id)


@router.post("/sync", response_model=schemas.TestSetSyncResponse)
@handle_database_exceptions(entity_name="test set")
def sync_test_set(
    data: schemas.TestSetSync,
    request: Request,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """Create or update a test set kept as a file in a repository, all or nothing.

    Every edited version of a test, or of a metric the file defines, is its own row, so runs
    from two branches never mix. The test set shows the default branch's versions, or the
    first synced branch's until the default branch has synced.
    """
    if len(data.tests) > MAX_BULK_ITEMS:
        raise HTTPException(status_code=422, detail=f"At most {MAX_BULK_ITEMS} tests per request")
    project_id = project_id_from_scope(db)
    if project_id is None:
        raise HTTPException(
            status_code=422,
            detail="A test set kept as a file belongs to a project: send X-Project-Id, or set "
            "RHESIS_PROJECT_ID.",
        )
    _require_sync_permissions(request, current_user, db, project_id, data)
    return test_set_sync.sync_test_set(
        db, data, project_id, str(current_user.organization_id), str(current_user.id)
    )


@router.post("/", response_model=schemas.TestSet)
@handle_database_exceptions(
    entity_name="test set", custom_unique_message="Test set with this name already exists"
)
def create_test_set(
    test_set: schemas.TestSetCreate,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Create a new test set."""
    organization_id, user_id = tenant_context
    return test_set_crud.create_test_set(
        db=db, test_set=test_set, organization_id=organization_id, user_id=user_id
    )


@router.get("/", response_model=list[schemas.TestSetDetail])
@with_count_header(model=models.TestSet, exclude_explorer_rows=True)
def read_test_sets(
    response: Response,
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = Query(None, alias="$filter", description="OData filter expression"),
    select: str | None = Query(
        None,
        alias="$select",
        description="Comma-separated list of fields to return",
    ),
    has_runs: bool | None = Query(
        None, description="Filter test sets by whether they have test runs"
    ),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Get test sets with flexible filtering.

    Explorer test sets (flagged via explorer_row) are omitted; list those
    via GET /explorer/.

    Args:
        skip: Number of items to skip
        limit: Maximum number of items to return
        sort_by: Field to sort by
        sort_order: Sort order (asc/desc)
        filter: OData filter string (use $filter in the query)
        has_runs: Filter test sets by whether they have test runs.
                 If True, only return test sets that have associated test runs.
                 If False, only return test sets that don't have test runs.
                 If None/omitted, return all test sets.
        db: Database session
        current_user: Current user
    """

    logger.debug(f"test_sets endpoint called with has_runs={has_runs}")

    organization_id, user_id = tenant_context
    results = test_set_crud.get_test_sets(
        db=db,
        skip=skip,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
        filter=filter,
        has_runs=has_runs,
        organization_id=organization_id,
        user_id=user_id,
    )
    return results


@router.get("/{test_set_identifier}", response_model=schemas.TestSetDetail)
def read_test_set(
    test_set_identifier: str,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    organization_id, user_id = tenant_context
    return resolve_test_set_or_raise(test_set_identifier, db, organization_id)


@router.delete("/bulk", response_model=schemas.TestSetBulkDeleteResponse)
def bulk_delete_test_sets(
    request: schemas.TestSetBulkDeleteRequest,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Delete multiple test sets at once.

    Registered before /{test_set_id} below -- FastAPI matches routes in
    registration order, so a literal /bulk path must come first or a
    /{test_set_id}-shaped route would swallow it (treating "bulk" as an id).
    """
    organization_id, user_id = tenant_context
    return test_set_crud.bulk_delete_test_sets(
        db=db,
        test_set_ids=request.test_set_ids,
        organization_id=organization_id,
        user_id=user_id,
    )


@router.delete("/{test_set_id}", response_model=schemas.TestSet)
def delete_test_set(
    test_set_id: uuid.UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    organization_id, user_id = tenant_context
    db_test_set = test_set_crud.delete_test_set(
        db, test_set_id=test_set_id, organization_id=organization_id, user_id=user_id
    )
    if db_test_set is None:
        raise HTTPException(status_code=404, detail="Test Set not found")
    return db_test_set


@router.put("/{test_set_identifier}", response_model=schemas.TestSet)
@handle_database_exceptions(
    entity_name="test set", custom_unique_message="Test set with this name already exists"
)
def update_test_set(
    test_set_identifier: str,
    test_set: schemas.TestSetUpdate,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Update an existing test set by UUID, nano_id, or slug."""
    organization_id, user_id = tenant_context
    test_set_id = resolve_test_set_or_raise(test_set_identifier, db, organization_id).id
    refuse_test_set_edit(db, test_set_id, organization_id)
    db_test_set = test_set_crud.update_test_set(
        db,
        test_set_id=test_set_id,
        test_set=test_set,
        organization_id=organization_id,
        user_id=user_id,
    )
    if db_test_set is None:
        raise HTTPException(status_code=404, detail="Test Set not found")

    try:
        update_test_set_attributes(
            db=db,
            test_set_id=str(test_set_id),
            organization_id=organization_id,
            user_id=user_id,
        )
    except Exception as e:
        logger.warning(f"Failed to regenerate test set attributes for {test_set_id}: {e}")

    return db_test_set


@router.get(
    "/{test_set_identifier}/download",
    response_class=StreamingResponse,
    **capability(Permission.TestSet.EXPORT),
)
@handle_database_exceptions(entity_name="test set")
def download_test_set_prompts(
    test_set_identifier: str,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),  # SECURITY: Extract tenant context
    current_user: User = Depends(require_current_user_or_token),
):
    # Resolve test set
    organization_id, user_id = tenant_context  # SECURITY: Get tenant context
    db_test_set = resolve_test_set_or_raise(test_set_identifier, db, organization_id)

    # Get prompts with organization filtering (SECURITY CRITICAL)
    prompts = get_prompts_for_test_set(db, db_test_set.id, organization_id)

    # Check if prompts list is empty before trying to create CSV
    if not prompts:
        raise HTTPException(
            status_code=404, detail=f"No prompts found in test set: {test_set_identifier}"
        )

    csv_data = prompts_to_csv(prompts)
    record_audit_event(
        audit_action(Permission.TestSet.EXPORT),
        organization_id,
        db=db,
        resource_id=db_test_set.id,
        resource_label=db_test_set.name,
        project_id=db_test_set.project_id,
    )

    response = StreamingResponse(iter([csv_data]), media_type="text/csv")
    response.headers["Content-Disposition"] = attachment_disposition(
        f"test_set_{test_set_identifier}.csv"
    )
    return response


@router.get("/{test_set_identifier}/test-tags", response_model=list[schemas.TestSetTestTag])
def get_test_set_test_tags(
    test_set_identifier: str,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """The tags on this set's tests, each with how many tests carry it."""
    db_test_set = resolve_test_set_or_raise(
        test_set_identifier, db, str(current_user.organization_id)
    )
    return [
        schemas.TestSetTestTag(name=name, test_count=count)
        for name, count in test_set_crud.get_test_set_test_tags(db, db_test_set.id)
    ]


@router.get("/{test_set_identifier}/tests", response_model=list[schemas.TestDetail])
def get_test_set_tests(
    test_set_identifier: str,
    response: Response,
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = Query(None, alias="$filter", description="OData filter expression"),
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get all tests associated with a test set."""
    db_test_set = resolve_test_set_or_raise(
        test_set_identifier, db, str(current_user.organization_id)
    )
    items, count = test_set_crud.get_test_set_tests(
        db=db,
        test_set_id=db_test_set.id,
        skip=skip,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
        filter=filter,
    )

    response.headers["X-Total-Count"] = str(count)
    return attach_kept_in_file(db, items, str(current_user.organization_id))


@router.post(
    "/{test_set_identifier}/execute/{endpoint_id}",
    **capability(Permission.TestSet.EXECUTE),
    dependencies=[per_user_rate_limit(EXECUTION_RATE_LIMIT)],
)
def execute_test_set(
    test_set_identifier: str,
    endpoint_id: uuid.UUID,
    test_configuration_attributes: schemas.ExecuteTestSetRequest = None,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
    _quota_gate: Organization = Depends(require_quota(QuotaResource.TEST_EXECUTIONS)),
    _job_capacity: None = Depends(require_job_capacity),
):
    """Submit a test set for execution against an endpoint.

    The request body can include:
    - execution_options: execution_mode (Parallel/Sequential) and repeats (1 to 10)
    - metrics: Optional list of execution-time metrics that override test set
               and requirement metrics. Each has id, name, and an optional target
               that replaces the metric's saved target for this run.
    - reference_test_run_id: Optional UUID of a previous test run whose outputs
               should be reused (re-scoring mode).
    - tests_tagged: Optional tag names; only the tests carrying them run.
    - tests_tagged_match: "any" (default) or "all" of those tags.
    - versions: Optional versions of a file's tests and metrics to run, as its sync
               returned them.
    """
    try:
        attributes = None
        if test_configuration_attributes and test_configuration_attributes.execution_options:
            attributes = test_configuration_attributes.execution_options

        organization_id, user_id = tenant_context
        metrics = run_metric_entries(
            db,
            organization_id,
            test_configuration_attributes.metrics if test_configuration_attributes else None,
        )

        reference_test_run_id = None
        execution_model_id = None
        evaluation_model_id = None
        if test_configuration_attributes:
            reference_test_run_id = test_configuration_attributes.reference_test_run_id
            execution_model_id = test_configuration_attributes.execution_model_id
            evaluation_model_id = test_configuration_attributes.evaluation_model_id

        experiment_id = None
        experiment_version = None
        experiment_environment = None
        versions = None
        if test_configuration_attributes:
            if test_configuration_attributes.versions:
                versions = test_configuration_attributes.versions.model_dump(
                    mode="json", exclude_none=True
                )
            experiment_id = test_configuration_attributes.experiment_id
            experiment_version = test_configuration_attributes.version
            experiment_environment = test_configuration_attributes.environment

        result = execute_test_set_on_endpoint(
            db=db,
            test_set_identifier=test_set_identifier,
            endpoint_id=endpoint_id,
            current_user=current_user,
            test_configuration_attributes=attributes,
            organization_id=organization_id,
            user_id=user_id,
            metrics=metrics,
            reference_test_run_id=reference_test_run_id,
            execution_model_id=execution_model_id,
            evaluation_model_id=evaluation_model_id,
            experiment_id=experiment_id,
            experiment_version=experiment_version,
            experiment_environment=experiment_environment,
            tests_tagged=test_configuration_attributes.tests_tagged
            if test_configuration_attributes
            else (),
            tests_tagged_match=test_configuration_attributes.tests_tagged_match
            if test_configuration_attributes
            else None,
            versions=versions,
        )
        return result

    except HTTPException:
        raise
    except Exception as e:
        http_exception = handle_execution_error(e, operation="execute test set")
        raise http_exception


@router.get("/{test_set_identifier}/last-run/{endpoint_id}")
def get_last_test_run(
    test_set_identifier: str,
    endpoint_id: uuid.UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Return the most recent completed test run for a test set + endpoint.

    Used by the frontend to show a hint when the user enables
    "Reuse Last Outputs" in the execution drawer.
    """
    from rhesis.backend.app.services.test_set import (
        get_last_completed_test_run,
    )

    organization_id, user_id = tenant_context
    result = get_last_completed_test_run(
        db=db,
        test_set_identifier=test_set_identifier,
        endpoint_id=endpoint_id,
        organization_id=str(current_user.organization_id),
        user_id=str(current_user.id),
    )
    if result is None:
        raise HTTPException(
            status_code=404,
            detail="No completed test run found for this test set and endpoint combination",
        )
    return result


@router.post(
    "/{test_set_id}/associate",
    response_model=schemas.TestSetBulkAssociateResponse,
    **capability(Permission.TestSet.UPDATE),
)
def associate_tests_with_test_set(
    test_set_id: uuid.UUID,
    request: schemas.TestSetBulkAssociateRequest,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Associate multiple existing tests with a test set in a single operation.
    """
    refuse_test_set_edit(db, test_set_id, str(current_user.organization_id))
    result = create_test_set_associations(
        db=db,
        test_set_id=str(test_set_id),
        test_ids=[str(test_id) for test_id in request.test_ids],
        organization_id=str(current_user.organization_id),
        user_id=str(current_user.id),
    )

    if not result["success"]:
        error_detail = {"message": result["message"], "metadata": result["metadata"]}
        raise HTTPException(status_code=400, detail=error_detail)

    return result


@router.post(
    "/{test_set_id}/disassociate",
    response_model=schemas.TestSetBulkDisassociateResponse,
    **capability(Permission.TestSet.UPDATE),
)
def disassociate_tests_from_test_set(
    test_set_id: uuid.UUID,
    request: schemas.TestSetBulkDisassociateRequest,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Remove associations between tests and a test set in a single operation.

    The input format should be:
    {
        "test_ids": ["uuid1", "uuid2", "uuid3"]
    }

    Notes:
    - All tests must exist in the database
    - The test set must exist in the database
    - Test associations will be removed in a single operation
    - If a test is not associated, it will be ignored
    """
    refuse_test_set_edit(db, test_set_id, str(current_user.organization_id))
    # Use the service method to handle the disassociation
    result = remove_test_set_associations(
        db=db,
        test_set_id=str(test_set_id),
        test_ids=[str(test_id) for test_id in request.test_ids],
        organization_id=str(current_user.organization_id),
        user_id=str(current_user.id),
    )

    if not result["success"]:
        raise HTTPException(status_code=400, detail=result["message"])

    return schemas.TestSetBulkDisassociateResponse(
        success=result["success"],
        total_tests=result["total_tests"],
        removed_associations=result["removed_associations"],
        message=result["message"],
    )


@router.get("/{test_set_identifier}/metrics", response_model=list[schemas.Metric])
def get_test_set_metrics(
    test_set_identifier: str,
    source: TestSetMetricSource = Query(
        TestSetMetricSource.TEST_SET,
        description=(
            "test_set: the metrics configured on the set. requirements: the metrics of its "
            "tests' requirements, which a run without set metrics judges."
        ),
    ),
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Get metrics associated with a test set.

    When a test set has associated metrics, those metrics override the default
    requirement-level metrics during test execution.

    If no metrics are associated, the test set will use the metrics defined
    on each test's requirement during execution.

    Args:
        test_set_identifier: The test set identifier (UUID, nano_id, or slug)
        db: Database session
        current_user: Current authenticated user

    Returns:
        List of metrics associated with the test set (empty list if none)
    """
    db_test_set = resolve_test_set_or_raise(
        test_set_identifier, db, str(current_user.organization_id)
    )
    if source is TestSetMetricSource.REQUIREMENTS:
        return metric_crud.get_test_set_requirement_metrics(db, db_test_set.id)
    return metric_crud.get_test_set_metrics(db, db_test_set.id, str(current_user.organization_id))


@router.post(
    "/{test_set_identifier}/metrics/{metric_id}",
    response_model=list[schemas.Metric],
    **capability(Permission.TestSet.UPDATE),
)
def add_metric_to_test_set(
    test_set_identifier: str,
    metric_id: uuid.UUID,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Add a metric to a test set.

    When a test set has associated metrics, those metrics override the default
    requirement-level metrics during test execution.

    Args:
        test_set_identifier: The test set identifier (UUID, nano_id, or slug)
        metric_id: The metric ID to add
        db: Database session
        current_user: Current authenticated user

    Returns:
        Updated list of metrics associated with the test set
    """
    db_test_set = resolve_test_set_or_raise(
        test_set_identifier, db, str(current_user.organization_id)
    )
    refuse_test_set_edit(db, db_test_set.id, str(current_user.organization_id))

    try:
        added = metric_crud.add_metric_to_test_set(
            db=db,
            test_set_id=db_test_set.id,
            metric_id=metric_id,
            user_id=current_user.id,
            organization_id=current_user.organization_id,
        )
        if not added:
            raise HTTPException(
                status_code=400, detail="Metric is already associated with this test set"
            )
        db.commit()
        return metric_crud.get_test_set_metrics(
            db, db_test_set.id, str(current_user.organization_id)
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.delete(
    "/{test_set_identifier}/metrics/{metric_id}",
    response_model=list[schemas.Metric],
    **capability(Permission.TestSet.UPDATE),
)
def remove_metric_from_test_set(
    test_set_identifier: str,
    metric_id: uuid.UUID,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Remove a metric from a test set.

    Args:
        test_set_identifier: The test set identifier (UUID, nano_id, or slug)
        metric_id: The metric ID to remove
        db: Database session
        current_user: Current authenticated user

    Returns:
        Updated list of metrics associated with the test set
    """
    db_test_set = resolve_test_set_or_raise(
        test_set_identifier, db, str(current_user.organization_id)
    )
    refuse_test_set_edit(db, db_test_set.id, str(current_user.organization_id))

    try:
        removed = metric_crud.remove_metric_from_test_set(
            db=db,
            test_set_id=db_test_set.id,
            metric_id=metric_id,
            organization_id=current_user.organization_id,
        )
        if not removed:
            raise HTTPException(
                status_code=400, detail="Metric is not associated with this test set"
            )
        db.commit()
        return metric_crud.get_test_set_metrics(
            db, db_test_set.id, str(current_user.organization_id)
        )
    except ValueError as e:
        raise HTTPException(status_code=404, detail=str(e))


@router.post(
    "/{test_set_identifier}/embeddings/compute-graph",
    response_model=EmbeddingGraphComputeResponse,
    **capability(Permission.TestSet.EXECUTE),
    dependencies=[
        Depends(require_embeddings_enabled),
        per_user_rate_limit(GENERATION_RATE_LIMIT),
    ],
)
def compute_test_set_embedding_graph(
    test_set_identifier: str,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Queue embedding graph computation for a test set.

    The worker generates missing test embeddings, then builds and stores the graph.
    """
    db_test_set = resolve_test_set_or_raise(
        test_set_identifier, db, str(current_user.organization_id)
    )
    task = compute_test_set_graph_task.delay(str(db_test_set.id), str(current_user.id))
    return EmbeddingGraphComputeResponse(status="pending", task_id=str(task.id))


# for pooling until task is ready
@router.get(
    "/{test_set_identifier}/embeddings/graph",
    response_model=EmbeddingGraphGetResponse,
    dependencies=[Depends(require_embeddings_enabled)],
)
def get_test_set_embedding_graph(
    test_set_identifier: str,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Get the embedding graph for a test set.
    """
    db_test_set = resolve_test_set_or_raise(
        test_set_identifier, db, str(current_user.organization_id)
    )
    attrs = db_test_set.attributes or {}
    graph = attrs.get("graph")
    if not graph:
        return EmbeddingGraphPendingResponse(status="pending")

    return EmbeddingGraphReadyResponse(status="ready", graph=Scatter2DGraph.model_validate(graph))
