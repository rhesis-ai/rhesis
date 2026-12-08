import uuid

from fastapi import Depends, File, Form, HTTPException, Query, Response, UploadFile
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.auth.capabilities import capability
from rhesis.backend.app.auth.feature_gates import require_embeddings_enabled
from rhesis.backend.app.auth.user_utils import require_current_user_or_token
from rhesis.backend.app.crud import source as source_crud
from rhesis.backend.app.dependencies import (
    OffLoopSession,
    get_off_loop_tenant_session,
    get_tenant_context,
    get_tenant_db_session,
    per_user_rate_limit,
)
from rhesis.backend.app.models.user import User
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.schemas.embedding import (
    EmbeddingGraphComputeResponse,
    EmbeddingGraphGetResponse,
    EmbeddingGraphPendingResponse,
    EmbeddingGraphReadyResponse,
    Scatter2DGraph,
)
from rhesis.backend.app.services.source import (
    drop_storage_owned_metadata,
    extract_source_content,
    get_source_file_content,
    refresh_source_content,
)
from rhesis.backend.app.services.source import (
    update_source as update_source_service,
)
from rhesis.backend.app.utils.content_disposition import attachment_disposition
from rhesis.backend.app.utils.database_exceptions import handle_database_exceptions
from rhesis.backend.app.utils.decorators import with_count_header
from rhesis.backend.app.utils.rate_limit import GENERATION_RATE_LIMIT
from rhesis.backend.jobs.embedding.graph import compute_source_graph_task

router = RhesisRouter(
    prefix="/sources",
    tags=["sources"],
    responses={404: {"description": "Not found"}},
    dependencies=[Depends(require_current_user_or_token)],
    resource="source",
)


@router.post("/", response_model=schemas.Source)
@handle_database_exceptions(
    entity_name="source", custom_unique_message="Source with this name already exists"
)
def create_source(
    source: schemas.SourceCreate,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Create a new source."""
    organization_id, user_id = tenant_context
    return source_crud.create_source(
        db=db,
        source=drop_storage_owned_metadata(source),
        organization_id=organization_id,
        user_id=user_id,
    )


@router.get("/", response_model=list[schemas.Source])
@with_count_header(model=models.Source)
def read_sources(
    response: Response,
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = Query(None, alias="$filter", description="OData filter expression"),
    select: str | None = Query(
        None,
        alias="$select",
        description="Comma-separated list of fields to return (e.g. id,title,description,url)",
    ),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get all sources with their related objects.

    Note: Content field is excluded for performance. Use /sources/{id}/content to get content.
    """
    organization_id, user_id = tenant_context
    results = source_crud.get_sources(
        db=db,
        skip=skip,
        limit=limit,
        sort_by=sort_by,
        sort_order=sort_order,
        filter=filter,
        organization_id=organization_id,
        user_id=user_id,
    )
    return results


@router.get("/{source_id}", response_model=schemas.Source)
def read_source(
    source_id: uuid.UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Get a source by ID.

    Note: Content field is excluded for performance. Use /sources/{id}/content to get content.
    """
    organization_id, user_id = tenant_context
    db_source = source_crud.get_source(
        db, source_id=source_id, organization_id=organization_id, user_id=user_id
    )
    if db_source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    return db_source


@router.delete("/bulk", response_model=schemas.SourceBulkDeleteResponse)
def bulk_delete_sources(
    request: schemas.SourceBulkDeleteRequest,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Delete multiple sources at once.

    Registered before /{source_id} below -- FastAPI matches routes in
    registration order, so a literal /bulk path must come first or a
    /{source_id}-shaped route would swallow it (treating "bulk" as an id).
    """
    organization_id, user_id = tenant_context
    return source_crud.bulk_delete_sources(
        db=db,
        source_ids=request.source_ids,
        organization_id=organization_id,
        user_id=user_id,
    )


@router.delete("/{source_id}")
def delete_source(
    source_id: uuid.UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Delete a source by ID."""
    organization_id, user_id = tenant_context
    db_source = source_crud.delete_source(
        db, source_id=source_id, organization_id=organization_id, user_id=user_id
    )
    if db_source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    return db_source


@router.put("/{source_id}", response_model=schemas.Source)
def update_source(
    source_id: uuid.UUID,
    source: schemas.SourceUpdate,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Update a source by ID."""
    organization_id, user_id = tenant_context
    db_source = update_source_service(
        db=db,
        source_id=source_id,
        source=drop_storage_owned_metadata(source),
        organization_id=organization_id,
        user_id=user_id,
    )
    if db_source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    return db_source


@router.post("/upload", response_model=schemas.SourceWithContent)
async def upload_source(
    file: UploadFile = File(...),
    title: str = Form(None),
    description: str = Form(None),
    db: OffLoopSession = Depends(get_off_loop_tenant_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Upload a file and create a Source record of type 'Document'.

    This endpoint combines file upload with Source creation:
    - Saves the file using Document handler
    - Creates a Source record with Document source_type_id
    - Populates source_metadata with file information
    - Extracts content from the uploaded file

    Note: Currently only supports Document type. Other source types (Website, API,
    Database, Code, Manual) can be created via the regular POST /sources/ endpoint.

    Args:
        file: The uploaded file
        title: Optional title for the source (defaults to filename)
        description: Optional description for the source
        db: Database session, used only inside ``anyio.to_thread.run_sync``
        tenant_context: Tenant context containing organization_id and user_id
        current_user: Current authenticated user

    Returns:
        schemas.SourceWithContent: Created source record with file metadata and extracted content

    Raises:
        HTTPException: If file upload fails or source creation fails
    """
    organization_id, user_id = tenant_context

    try:
        return await refresh_source_content(
            db=db,
            file=file,
            organization_id=str(organization_id),
            user_id=str(user_id),
            source_type_value="Document",  # Default to Document for file uploads
            title=title,
            description=description,
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e


@router.post("/{source_id}/extract")
async def extract_source_content_endpoint(
    source_id: uuid.UUID,
    db: OffLoopSession = Depends(get_off_loop_tenant_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Extract text content from an uploaded source file.

    This endpoint:
    - Validates the source has a supported source type
    - Retrieves the file from storage (for Document types)
    - Extracts text content using the appropriate handler
    - Updates the Source record with extracted content

    Args:
        source_id: UUID of the source to extract content from
        db: Database session, used only inside ``anyio.to_thread.run_sync``
        tenant_context: Tenant context containing organization_id and user_id
        current_user: Current authenticated user

    Returns:
        dict: Extraction result with content and metadata

    Raises:
        HTTPException: If source not found, unsupported source type, or extraction fails
    """
    organization_id, user_id = tenant_context

    try:
        return await extract_source_content(
            db=db,
            source_id=source_id,
            organization_id=str(organization_id),
            user_id=str(user_id),
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=f"Failed to extract content: {str(e)}") from e
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=404, detail="Source file not found. Please check the file path."
        ) from e


@router.get("/{source_id}/content", response_model=schemas.SourceWithContent)
def read_source_with_content(
    source_id: uuid.UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Get source with content field included.

    This endpoint explicitly loads the content field which is deferred by default
    for performance reasons.

    Use this endpoint when you need the source content. For most use cases,
    use GET /sources/{id} instead to avoid loading large content fields.
    """
    organization_id, user_id = tenant_context
    db_source = source_crud.get_source_with_content(
        db, source_id=source_id, organization_id=organization_id, user_id=user_id
    )
    if db_source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    return db_source


@router.post(
    "/{source_id}/embeddings/compute-graph",
    response_model=EmbeddingGraphComputeResponse,
    **capability("source:update"),
    dependencies=[
        Depends(require_embeddings_enabled),
        per_user_rate_limit(GENERATION_RATE_LIMIT),
    ],
)
def compute_source_embedding_graph(
    source_id: uuid.UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Queue background computation of a 2D embedding graph over this source's chunks."""
    organization_id, user_id = tenant_context
    db_source = source_crud.get_source(
        db, source_id, organization_id=organization_id, user_id=user_id
    )
    if db_source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    task = compute_source_graph_task.delay(str(source_id), user_id)
    return EmbeddingGraphComputeResponse(status="pending", task_id=str(task.id))


@router.get(
    "/{source_id}/embeddings/graph",
    response_model=EmbeddingGraphGetResponse,
    dependencies=[Depends(require_embeddings_enabled)],
)
def get_source_embedding_graph(
    source_id: uuid.UUID,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """Return the persisted embedding graph from ``source_metadata`` when available."""
    organization_id, user_id = tenant_context
    db_source = source_crud.get_source(
        db, source_id, organization_id=organization_id, user_id=user_id
    )
    if db_source is None:
        raise HTTPException(status_code=404, detail="Source not found")
    meta = db_source.source_metadata or {}
    graph = meta.get("graph")
    if not graph:
        return EmbeddingGraphPendingResponse(status="pending")
    return EmbeddingGraphReadyResponse(status="ready", graph=Scatter2DGraph.model_validate(graph))


@router.get("/{source_id}/file")
async def get_source_file(
    source_id: uuid.UUID,
    db: OffLoopSession = Depends(get_off_loop_tenant_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Retrieve the raw file content from storage.

    This endpoint:
    - Validates the source has a supported source type
    - Gets the file path from the Source record (for Document types)
    - Retrieves the raw file content from storage
    - Returns the content as a streaming response

    Args:
        source_id: UUID of the source to get content from
        db: Database session, used only inside ``anyio.to_thread.run_sync``
        tenant_context: Tenant context containing organization_id and user_id
        current_user: Current authenticated user

    Returns:
        StreamingResponse: Raw file content

    Raises:
        HTTPException: If source not found, unsupported source type, or file retrieval fails
    """
    organization_id, user_id = tenant_context

    try:
        content, content_type, filename = await get_source_file_content(
            db=db,
            source_id=source_id,
            organization_id=str(organization_id),
            user_id=str(user_id),
        )

        # Return as streaming response
        return StreamingResponse(
            iter([content]),
            media_type=content_type,
            headers={
                "Content-Disposition": attachment_disposition(filename),
                "Content-Length": str(len(content)),
            },
        )
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except FileNotFoundError as e:
        raise HTTPException(
            status_code=404, detail="Source file not found. Please check the file path."
        ) from e
