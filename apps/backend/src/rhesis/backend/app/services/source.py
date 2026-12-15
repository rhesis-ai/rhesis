import logging
import uuid
from pathlib import Path
from typing import Optional

import anyio
from fastapi import UploadFile
from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.crud import source as source_crud
from rhesis.backend.app.crud import type_lookup as type_lookup_crud
from rhesis.backend.app.services.chunking import auto_chunk_source
from rhesis.backend.app.services.handlers import get_source_handler
from rhesis.backend.app.services.storage_service import StorageService

logger = logging.getLogger(__name__)


# not only document, but also other source types
# retrieve the source type by id
def get_source_type_by_value(
    db: Session, organization_id: str, source_type_value: str
) -> Optional[models.TypeLookup]:
    """
    Get a specific source type by its value.

    Args:
        db: Database session
        organization_id: Organization ID for tenant context
        source_type_value: The source type value (e.g., "Document", "Website")

    Returns:
        TypeLookup: The source type, or None if not found
    """
    return type_lookup_crud.get_type_lookup_by_name_and_value(
        db, type_name="SourceType", type_value=source_type_value, organization_id=organization_id
    )


def update_source(
    db: Session,
    source_id: uuid.UUID,
    source: schemas.SourceUpdate,
    organization_id: str,
    user_id: str,
) -> Optional[models.Source]:
    """
    Update a source and re-chunk when text content is supplied in the payload.

    If ``content`` is present runs ``auto_chunk_source`` so chunks stay aligned with new content.
    """
    payload = source.model_dump(exclude_unset=True)
    content_in_request = "content" in payload

    updated = source_crud.update_source(
        db=db,
        source_id=source_id,
        source=source,
        organization_id=organization_id,
        user_id=user_id,
    )
    if updated is None:
        return None

    # Auto-chunk source only if content is present in the request
    if content_in_request:
        auto_chunk_source(db, source_id, organization_id, user_id)

    return updated


def _load_source_type_id(db: Session, organization_id: str, source_type_value: str) -> uuid.UUID:
    """Resolve a source type value to its id."""
    source_type = get_source_type_by_value(db, organization_id, source_type_value)
    if not source_type:
        raise ValueError(
            f"Source type '{source_type_value}' not found. Please ensure database is initialized."
        )
    return source_type.id


def _warm_response_relationships(source: models.Source) -> None:
    """Load what the Source response schema reads, while still off the loop.

    The callers are ``async def`` routes, so a relationship left unloaded here
    would emit its SELECT during response serialization -- on the event loop.
    """
    for attribute in ("tags", "source_type", "user", "counts"):
        getattr(source, attribute, None)


# source_metadata is free-form, but these keys name a file in storage and are
# written only by the upload flow. A create or update carries whatever the
# caller sent, so they are dropped there rather than trusted.
STORAGE_OWNED_METADATA_KEYS = frozenset({"file_path"})


def drop_storage_owned_metadata(source: schemas.SourceBase) -> schemas.SourceBase:
    """Return ``source`` without any client-supplied storage keys."""
    metadata = source.source_metadata
    if not metadata or not STORAGE_OWNED_METADATA_KEYS.intersection(metadata):
        return source
    cleaned = {k: v for k, v in metadata.items() if k not in STORAGE_OWNED_METADATA_KEYS}
    return source.model_copy(update={"source_metadata": cleaned})


def _persist_uploaded_source(
    db: Session, source_data: schemas.SourceCreate, organization_id: str, user_id: str
) -> models.Source:
    """Create the Source row and chunk it."""
    created_source = source_crud.create_source(
        db=db, source=source_data, organization_id=organization_id, user_id=user_id
    )
    auto_chunk_source(db, created_source.id, organization_id, user_id)
    _warm_response_relationships(created_source)
    return created_source


async def refresh_source_content(
    db: Session,
    file: UploadFile,
    organization_id: str,
    user_id: str,
    source_type_value: str,
    title: Optional[str] = None,
    description: Optional[str] = None,
) -> models.Source:
    """
    Upload a file and create a Source record with the specified source type.

    This function handles the complete workflow:
    - Validates file and gets source type
    - Saves file using appropriate handler
    - Extracts content from the file
    - Creates Source record with metadata and content

    Args:
        db: Database session
        file: The uploaded file
        organization_id: Organization ID for tenant context
        user_id: User ID for tenant context
        source_type_value: Type of source (e.g., "Document", "Website") - defaults to "Document"
        title: Optional title for the source (defaults to filename)
        description: Optional description for the source

    Returns:
        Source: Created source record with file metadata and extracted content

    Raises:
        ValueError: If file validation fails or source creation fails
    """
    # Get the specified source type
    source_type_id = await anyio.to_thread.run_sync(
        _load_source_type_id, db, organization_id, source_type_value
    )

    # Initialize handler based on source type
    handler = get_source_handler(source_type_value)

    # Save file and get metadata. No session is handed over: the handler awaits
    # storage I/O, so any query it made would run on the event loop.
    file_metadata = await handler.save_source(
        file=file,
        organization_id=organization_id,
        source_id=str(uuid.uuid4()),  # Generate unique source ID
        user_id=user_id,  # Pass user_id for uploader name in metadata
    )

    # Extract content separately
    extracted_content = None
    try:
        extracted_content = await handler.extract_source_content(file_metadata["file_path"])
    except Exception as e:
        # Log extraction error but don't fail the upload
        logger.warning(f"Failed to extract content from {file.filename}: {str(e)}")

    # Create Source record
    source_data = schemas.SourceCreate(
        title=title or file.filename,
        description=description,
        source_type_id=source_type_id,  # Use the dynamic source type
        source_metadata=file_metadata,  # File metadata (size, hash, path, etc.)
        organization_id=organization_id,
        user_id=user_id,
        content=extracted_content,  # Extracted text content
    )

    # Save to database
    return await anyio.to_thread.run_sync(
        _persist_uploaded_source, db, source_data, organization_id, user_id
    )


def validate_source_for_extraction(
    db: Session, source_id: uuid.UUID, organization_id: str, user_id: str
) -> tuple[models.Source, str]:
    """
    Validate that a source exists and is suitable for content extraction.

    Args:
        db: Database session
        source_id: UUID of the source to validate
        organization_id: Organization ID for tenant context
        user_id: User ID for tenant context

    Returns:
        tuple: (Source model, file_path)

    Raises:
        ValueError: If source validation fails
    """
    # Get the source record
    db_source = source_crud.get_source(
        db, source_id=source_id, organization_id=organization_id, user_id=user_id
    )
    if db_source is None:
        raise ValueError("Source not found")

    # Validate source type is Document
    if not db_source.source_type_id:
        raise ValueError("Source has no type specified")

    # Get source type details
    source_type = type_lookup_crud.get_type_lookup(
        db, db_source.source_type_id, organization_id=organization_id, user_id=user_id
    )
    if not source_type:
        raise ValueError("Source type not found.")

    # Check if source has file metadata
    if not db_source.source_metadata or "file_path" not in db_source.source_metadata:
        raise ValueError("Source has no uploaded file")

    # The stored path decides which file is read, so confirm it is still one of
    # this organization's own before handing it to storage.
    file_path = StorageService().resolve_org_scoped_path(
        db_source.source_metadata["file_path"], organization_id
    )
    return db_source, file_path


def _load_handler_target(
    db: Session, source_id: uuid.UUID, organization_id: str, user_id: str
) -> tuple[str, str]:
    """Validate a source and return ``(file_path, source_type_value)``.

    Runs in a worker thread: the callers await storage I/O afterwards and must
    not touch the session from the event loop.
    """
    db_source, file_path = validate_source_for_extraction(db, source_id, organization_id, user_id)

    source_type = type_lookup_crud.get_type_lookup(
        db, db_source.source_type_id, organization_id=organization_id, user_id=user_id
    )
    if not source_type:
        raise ValueError("Source type not found.")

    return file_path, source_type.type_value


def _store_extracted_content(
    db: Session, source_id: uuid.UUID, content: str, organization_id: str, user_id: str
):
    """Save extracted content, re-chunk, and return the new ``updated_at``.

    Runs in a worker thread.
    """
    updated_source = source_crud.update_source(
        db,
        source_id=source_id,
        source=schemas.SourceUpdate(content=content),
        organization_id=organization_id,
        user_id=user_id,
    )

    auto_chunk_source(db, source_id, organization_id, user_id)

    return updated_source.updated_at


async def extract_source_content(
    db: Session, source_id: uuid.UUID, organization_id: str, user_id: str
) -> dict:
    """
    Extract text content from an uploaded source file and update the source record.

    Args:
        db: Database session
        source_id: UUID of the source to extract content from
        organization_id: Organization ID for tenant context
        user_id: User ID for tenant context

    Returns:
        dict: Extraction result with content and metadata

    Raises:
        ValueError: If source validation or extraction fails
    """
    # Validate source and resolve its handler type
    file_path, source_type_value = await anyio.to_thread.run_sync(
        _load_handler_target, db, source_id, organization_id, user_id
    )

    # Initialize handler based on source type
    handler = get_source_handler(source_type_value)

    # Extract content using handler
    content = await handler.extract_source_content(file_path)

    # Update the source with extracted content
    extracted_at = await anyio.to_thread.run_sync(
        _store_extracted_content, db, source_id, content, organization_id, user_id
    )

    return {
        "source_id": str(source_id),
        "content": content,
        "format": Path(file_path).suffix.lstrip("."),
        "extracted_at": extracted_at,
    }


async def get_source_file_content(
    db: Session, source_id: uuid.UUID, organization_id: str, user_id: str
) -> tuple[bytes, str, str]:
    """
    Retrieve the raw file content from storage for a source.

    Args:
        db: Database session
        source_id: UUID of the source to get content from
        organization_id: Organization ID for tenant context
        user_id: User ID for tenant context

    Returns:
        tuple: (file_content, content_type, filename)

    Raises:
        ValueError: If source validation fails
    """
    # Validate source and resolve its handler type
    file_path, source_type_value = await anyio.to_thread.run_sync(
        _load_handler_target, db, source_id, organization_id, user_id
    )

    # Initialize handler based on source type
    handler = get_source_handler(source_type_value)

    # Get file content
    content = await handler.get_source_content(file_path)

    # Determine content type from file extension
    file_extension = Path(file_path).suffix.lower()
    content_type_map = {
        ".pdf": "application/pdf",
        ".txt": "text/plain",
        ".md": "text/markdown",
        ".html": "text/html",
        ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        ".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        ".pptx": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
    }
    content_type = content_type_map.get(file_extension, "application/octet-stream")

    return content, content_type, Path(file_path).name
