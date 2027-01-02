import logging
from typing import Annotated, List, Optional
from uuid import UUID

import anyio
from fastapi import Body, Depends, HTTPException, Query, Request, Response
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.auth.capabilities import Permission, capability
from rhesis.backend.app.auth.quota_gates import require_quota
from rhesis.backend.app.auth.rbac import project_id_from_scope, require_permission
from rhesis.backend.app.auth.user_utils import require_current_user_or_token
from rhesis.backend.app.crud import endpoint as endpoint_crud
from rhesis.backend.app.crud import file as file_crud
from rhesis.backend.app.crud import test as test_crud
from rhesis.backend.app.crud import test_set as test_set_crud
from rhesis.backend.app.dependencies import (
    OffLoopSession,
    get_off_loop_tenant_session,
    get_tenant_context,
    get_tenant_db_session,
    per_user_rate_limit,
)
from rhesis.backend.app.error_handlers import internal_error
from rhesis.backend.app.models.organization import Organization
from rhesis.backend.app.models.user import User
from rhesis.backend.app.quota import QuotaResource
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.schemas.evaluation_contract import EvaluationContractStatus
from rhesis.backend.app.services.insights import InsightsValidationError, ids_query
from rhesis.backend.app.services.kept_in_file import (
    attach_kept_in_file,
    refuse_test_edit,
    refuse_test_set_edit,
)
from rhesis.backend.app.services.test import (
    bulk_create_tests,
    extract_test_from_conversation,
    resolve_test_entity_names,
)
from rhesis.backend.app.services.test_interpretation import contract_status, ensure_contract
from rhesis.backend.app.utils.crud_utils import count_items
from rhesis.backend.app.utils.database_exceptions import handle_database_exceptions
from rhesis.backend.app.utils.decorators import with_count_header
from rhesis.backend.app.utils.execution_validation import (
    handle_execution_error,
    model_setup_http_exception,
)
from rhesis.backend.app.utils.hidden_rows import only_listed_tests
from rhesis.backend.app.utils.model_errors import ModelNotConfiguredError
from rhesis.backend.app.utils.rate_limit import (
    EXECUTION_RATE_LIMIT,
    GENERATION_RATE_LIMIT,
)

logger = logging.getLogger(__name__)


def _forced(request: Request) -> bool:
    """Only a forced re-interpretation is sure to call the LLM."""
    return request.query_params.get("force", "").lower() in ("1", "true", "yes", "on")


router = RhesisRouter(
    prefix="/tests", tags=["tests"], responses={404: {"description": "Not found"}}, resource="test"
)


@router.post("/", response_model=schemas.Test)
@handle_database_exceptions(
    entity_name="test", custom_unique_message="Test with this name already exists"
)
def create_test(
    test: schemas.TestCreate,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Create a new test."""
    organization_id, user_id = tenant_context
    test_data = resolve_test_entity_names(db, test.model_dump(), organization_id, user_id)
    return test_crud.create_test(
        db=db, test=test_data, organization_id=organization_id, user_id=user_id
    )


@router.post("/bulk", response_model=schemas.TestBulkCreateResponse)
def create_tests_bulk(
    test_data: schemas.TestBulkCreateRequest,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Create multiple tests in a single operation.

    The input format should be:
    {
        "tests": [
            {
                "prompt": {
                    "content": "Prompt text",
                    "language_code": "en",
                    "expected_response": "Optional expected response"
                },
                "requirement": "Requirement name",  # Optional
                "category": "Category name",  # Optional, "General" by default
                "topic": "Topic name",  # Optional, "General" by default
                "test_configuration": {},  # Optional test configuration
                "test_parameters": {},  # Optional values for the endpoint's request templates
                "metadata": {},  # Optional, stored as the test's test_metadata
                "assignee_id": "uuid",  # Optional assignee ID
                "owner_id": "uuid",  # Optional owner ID
                "status": "string",    # Optional status name
                "priority": "number"   # Optional priority value
            }
        ],
        "test_set_id": "optional-uuid"  # Optional test set ID to associate tests with
    }

    Returns:
        200: Tests created successfully, with the ids of the created tests in `test_ids`
        400: Invalid request format or validation error
        404: Referenced entity not found
        500: Server error during processing
    """
    try:
        if not test_data.tests:
            raise HTTPException(status_code=400, detail="No tests provided in request")
        if test_data.test_set_id:
            refuse_test_set_edit(db, test_data.test_set_id, str(current_user.organization_id))

        tests = bulk_create_tests(
            db=db,
            tests_data=test_data.tests,
            organization_id=str(current_user.organization_id),
            user_id=str(current_user.id),
            test_set_id=str(test_data.test_set_id) if test_data.test_set_id else None,
        )

        return schemas.TestBulkCreateResponse(
            success=True,
            total_tests=len(tests),
            message=f"Successfully created {len(tests)} tests",
            test_ids=tests,
        )
    except HTTPException:
        # The empty-request 400 above is raised inside this try; without this
        # arm the broad handler below turns it into a 500.
        raise
    except ValueError as e:
        # Handle validation errors
        raise HTTPException(status_code=400, detail=str(e))
    except KeyError as e:
        # Handle missing required fields
        raise HTTPException(status_code=400, detail=f"Missing required field: {str(e)}")
    except IntegrityError:
        # Handle database integrity errors (e.g., duplicate unique values)
        raise HTTPException(
            status_code=409,
            detail="Database integrity error: A record with the same unique values already exists",
        )
    except Exception as e:
        if "not found" in str(e).lower():
            # A caller error, so: no stack in the log, and the message names what
            # they can act on. The test set id is the only reference they supplied
            # -- everything else a bulk test refers to is get-or-created.
            logger.warning("Referenced entity missing while creating tests in bulk: %s", e)
            missing = (
                f"Test set {test_data.test_set_id} not found or not accessible"
                if test_data.test_set_id
                else "A referenced entity was not found"
            )
            raise HTTPException(status_code=404, detail=missing) from e
        raise internal_error(e, context="creating tests in bulk") from e


@router.delete("/bulk", response_model=schemas.TestBulkDeleteResponse)
def bulk_delete_tests(
    request: schemas.TestBulkDeleteRequest,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Delete multiple tests at once.

    Soft-deletes every test in one transaction and recomputes each affected
    test set's attributes once, rather than once per deleted test.

    Registered before /{test_id} routes below -- FastAPI matches routes in
    registration order, so a literal /bulk path must come first or a
    /{test_id}-shaped route would swallow it (treating "bulk" as an id).
    """
    organization_id, user_id = tenant_context
    refuse_test_edit(db, request.test_ids, organization_id)
    return test_crud.bulk_delete_tests(
        db=db, test_ids=request.test_ids, organization_id=organization_id, user_id=user_id
    )


@router.post(
    "/extract-from-conversation",
    response_model=schemas.ConversationTestExtractionResponse,
    dependencies=[per_user_rate_limit(GENERATION_RATE_LIMIT)],
)
def extract_test_from_conversation_endpoint(
    request: schemas.ConversationToTestRequest,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Extract test metadata from a conversation without creating a test.

    Returns pre-filled fields that the user can review and edit in a
    drawer before saving.
    """
    try:
        return extract_test_from_conversation(
            db=db,
            messages=request.messages,
            user=current_user,
            test_type=request.test_type or "Multi-Turn",
        )
    except ModelNotConfiguredError as e:
        # Save-as-test has always answered 400, deployment default included.
        raise model_setup_http_exception(e, "create a test from this conversation", 400) from e
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.get("/", response_model=List[schemas.TestDetail])
# Both mirror the filters test_crud.get_tests applies, so the count matches the rows.
@with_count_header(
    model=models.Test,
    exclude_explorer_rows=True,
    extra_filter=only_listed_tests,
)
def read_tests(
    response: Response,
    skip: int = 0,
    limit: int = 100,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = Query(None, alias="$filter", description="OData filter expression"),
    select: str | None = Query(
        None,
        alias="$select",
        description="Comma-separated list of fields to return (e.g. id,prompt,requirement)",
    ),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get all tests with their related objects.

    Explorer tests (flagged via explorer_row) are omitted; they are reachable
    through the /explorer API only.
    """
    organization_id, user_id = tenant_context
    tests = test_crud.get_tests(
        db,
        skip=skip,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
        filter=filter,
        organization_id=organization_id,
        user_id=user_id,
    )
    return attach_kept_in_file(db, tests, organization_id)


@router.post(
    "/by-insights",
    response_model=List[schemas.TestDetail],
    **capability(Permission.Test.READ),
)
def read_tests_by_insights(
    response: Response,
    insights: Annotated[schemas.InsightsTestsQuery, Body(embed=True)],
    skip: int = 0,
    limit: int = 100,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = Query(None, alias="$filter", description="OData filter expression"),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    _insights_access=Depends(require_permission(Permission.Insights.READ)),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get the tests behind an Insights number, paged, sorted and filtered like GET /tests."""
    organization_id, user_id = tenant_context
    try:
        test_ids = ids_query(
            db,
            entity=insights.entity,
            filters=insights.filters,
            outcome=insights.outcome,
            organization_id=organization_id,
            runs=insights.runs,
        )
    except InsightsValidationError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    extra_filter = test_crud.with_ids(test_ids)
    response.headers["X-Total-Count"] = str(
        count_items(
            db,
            models.Test,
            filter,
            organization_id,
            user_id,
            exclude_explorer_rows=True,
            extra_filter=extra_filter,
        )
    )
    tests = test_crud.get_tests(
        db,
        skip=skip,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
        filter=filter,
        organization_id=organization_id,
        user_id=user_id,
        extra_filter=extra_filter,
    )
    return attach_kept_in_file(db, tests, organization_id)


@router.get("/facets", response_model=schemas.TestFacets)
def read_test_facets(
    test_set_id: UUID | None = Query(None, description="Scope facets to a specific test set"),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Return the distinct values a test filter drawer can offer.

    Optionally scoped to a single test set via ``test_set_id``.
    """
    organization_id, _ = tenant_context
    return test_crud.get_test_facets(
        db,
        organization_id=organization_id,
        project_id=project_id_from_scope(db),
        test_set_id=test_set_id,
    )


@router.get("/{test_id}/test_sets", response_model=List[schemas.TestSet])
def get_test_test_sets(
    test_id: UUID,
    response: Response,
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: Optional[str] = None,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get all test sets that contain the given test with optional filtering."""
    organization_id, user_id = tenant_context
    db_test = test_crud.get_test(
        db, test_id=test_id, organization_id=organization_id, user_id=user_id
    )
    if db_test is None:
        raise HTTPException(status_code=404, detail="Test not found")

    items, count = test_set_crud.get_test_sets_for_test(
        db=db,
        test_id=test_id,
        skip=skip,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
        organization_id=organization_id,
        user_id=user_id,
        filter=filter,
    )
    response.headers["X-Total-Count"] = str(count)
    return items


@router.get("/{test_id}", response_model=schemas.TestDetail)
def read_test(
    test_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get a specific test by ID with its related objects"""
    organization_id, user_id = tenant_context
    db_test = test_crud.get_test_detail(
        db, test_id=test_id, organization_id=organization_id, user_id=user_id
    )
    if db_test is None:
        raise HTTPException(status_code=404, detail="Test not found")
    # A metric's tuning cases are reachable only through their metric, so the
    # identifier must not work here either.
    if db_test.metric_id is not None:
        raise HTTPException(status_code=404, detail="Test not found")
    attach_kept_in_file(db, [db_test], organization_id)
    return db_test


@router.get(
    "/{test_id}/interpretation",
    response_model=EvaluationContractStatus,
    **capability(Permission.Test.READ),
)
def read_test_interpretation(
    test_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get how this test's goal and restrictions were interpreted for scoring.

    A pure read -- it never interprets, so opening the review panel costs nothing. Use POST to
    derive or refresh the interpretation.
    """
    organization_id, user_id = tenant_context
    db_test = test_crud.get_test(
        db, test_id=test_id, organization_id=organization_id, user_id=user_id
    )
    if db_test is None:
        raise HTTPException(status_code=404, detail="Test not found")
    return contract_status(db_test)


@router.post(
    "/{test_id}/interpretation",
    response_model=EvaluationContractStatus,
    **capability(Permission.Test.UPDATE),
    dependencies=[per_user_rate_limit(GENERATION_RATE_LIMIT, when=_forced)],
)
def interpret_test(
    test_id: UUID,
    force: bool = Query(
        False,
        description="Re-interpret even when the stored interpretation matches the current wording",
    ),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Derive (or refresh) how this test will be interpreted for scoring.

    Costs an LLM call, so it is a POST behind an explicit action rather than a side effect of
    reading the test. Without ``force`` this is a no-op when the stored interpretation already
    matches the current wording.
    """
    organization_id, user_id = tenant_context
    db_test = test_crud.get_test_detail(
        db, test_id=test_id, organization_id=organization_id, user_id=user_id
    )
    if db_test is None:
        raise HTTPException(status_code=404, detail="Test not found")

    ensure_contract(db, db_test, user_id=str(current_user.id), force=force)
    db.commit()
    return contract_status(db_test)


@router.put("/{test_id}", response_model=schemas.Test)
def update_test(
    test_id: UUID,
    test: schemas.TestUpdate,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Update an existing test."""
    organization_id, user_id = tenant_context
    db_test = test_crud.get_test(
        db, test_id=test_id, organization_id=organization_id, user_id=user_id
    )
    if db_test is None:
        raise HTTPException(status_code=404, detail="Test not found")
    refuse_test_edit(db, [test_id], organization_id)

    test_data = resolve_test_entity_names(
        db, test.model_dump(exclude_unset=True), organization_id, user_id, is_create=False
    )
    return test_crud.update_test(
        db=db, test_id=test_id, test=test_data, organization_id=organization_id, user_id=user_id
    )


@router.delete("/{test_id}", response_model=schemas.Test)
def delete_test(
    test_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Delete a test"""
    organization_id, user_id = tenant_context
    db_test = test_crud.get_test(
        db, test_id=test_id, organization_id=organization_id, user_id=user_id
    )
    if db_test is None:
        raise HTTPException(status_code=404, detail="Test not found")
    refuse_test_edit(db, [test_id], organization_id)

    return test_crud.delete_test(
        db=db, test_id=test_id, organization_id=organization_id, user_id=user_id
    )


def _check_execution_prerequisites(
    db: Session,
    endpoint_id: UUID,
    organization_id: str,
    user_id: str,
) -> None:
    """Check the target endpoint exists. Runs in a worker thread.

    The models are checked in ``execute_test_in_place``, once the test is loaded.
    """
    db_endpoint = endpoint_crud.get_endpoint(
        db,
        endpoint_id=endpoint_id,
        organization_id=organization_id,
        user_id=user_id,
    )
    if not db_endpoint:
        raise HTTPException(status_code=404, detail="Endpoint not found")


@router.post(
    "/execute",
    response_model=schemas.TestExecuteResponse,
    **capability(Permission.TestSet.EXECUTE),
    dependencies=[per_user_rate_limit(EXECUTION_RATE_LIMIT)],
)
async def execute_test_endpoint(
    request: schemas.TestExecuteRequest,
    db: OffLoopSession = Depends(get_off_loop_tenant_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
    _quota_gate: Organization = Depends(require_quota(QuotaResource.TEST_EXECUTIONS)),
):
    """
    Execute a test in-place without worker infrastructure or database persistence.

    This endpoint enables synchronous test execution for development, testing, or
    lightweight scenarios. Results are returned immediately without creating TestRun
    or TestResult database records.

    **Two execution modes:**

    1. **Existing test**: Provide `test_id` to execute an existing test
    2. **Inline test**: Provide complete test definition:
       - For single-turn: `prompt` + `requirement` + `topic` + `category`
       - For multi-turn: `test_configuration` (with goal) + `requirement` + `topic` + `category`

    **Parameters:**
    - `test_id`: Optional UUID of existing test
    - `endpoint_id`: Required UUID of endpoint to execute against
    - `evaluate_metrics`: Whether to evaluate and return test_metrics (default: True)
    - `prompt`: For single-turn tests (if test_id not provided)
    - `test_configuration`: For multi-turn tests (if test_id not provided)
    - `requirement`, `topic`, `category`: Required if test_id not provided
    - `test_type`: Optional, auto-detected if not provided

    **Returns:**
    - `test_id`: Test identifier
    - `prompt_id`: Prompt identifier (single-turn only)
    - `execution_time`: Milliseconds it took to get the output, without the scoring
    - `test_output`: Raw endpoint output (always returned)
    - `test_metrics`: Evaluated metrics (only if evaluate_metrics=True)
    - `status`: Pass/Fail/Error/Pending status
    - `test_configuration`: Test configuration (multi-turn only)

    **Example requests:**

    ```json
    // Execute existing test
    {
      "test_id": "uuid-here",
      "endpoint_id": "uuid-here",
      "evaluate_metrics": true
    }

    // Execute inline single-turn test
    {
      "endpoint_id": "uuid-here",
      "evaluate_metrics": true,
      "prompt": {
        "content": "What is 2+2?",
        "language_code": "en",
        "expected_response": "4"
      },
      "requirement": "Mathematical Reasoning",
      "topic": "Arithmetic",
      "category": "Math"
    }

    // Execute inline multi-turn test
    {
      "endpoint_id": "uuid-here",
      "evaluate_metrics": true,
      "test_configuration": {
        "goal": "Book a flight to Paris",
        "max_turns": 10,
        "min_turns": 5
      },
      "requirement": "Task Completion",
      "topic": "Travel",
      "category": "Booking"
    }
    ```

    **Errors:**
    - 400: Invalid request (missing required fields, validation errors)
    - 404: Test or endpoint not found
    - 500: Execution error
    """
    organization_id, user_id = tenant_context

    try:
        # Endpoint existence, off the event loop.
        await anyio.to_thread.run_sync(
            _check_execution_prerequisites,
            db,
            request.endpoint_id,
            organization_id,
            user_id,
        )

        # Validate request data based on Pydantic model (already validated)
        # The schema's model_post_init handles validation of required fields

        # Convert request to dict for service
        request_data = request.model_dump(mode="json")

        # Execute test in-place
        from rhesis.backend.app.services.test_execution import execute_test_in_place

        result = await execute_test_in_place(
            db=db,
            request_data=request_data,
            endpoint_id=str(request.endpoint_id),
            organization_id=organization_id,
            user_id=user_id,
            evaluate_metrics=request.evaluate_metrics,
            current_user=current_user,
        )

        return result

    except HTTPException:
        raise
    except Exception as e:
        http_exception = handle_execution_error(e, operation="execute test")
        raise http_exception


@router.get("/{test_id}/files", response_model=List[schemas.FileResponse])
def list_test_files(
    test_id: UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """List input files attached to a test."""
    organization_id, user_id = tenant_context
    return file_crud.get_files_for_entity(db, test_id, "Test", organization_id, user_id)
