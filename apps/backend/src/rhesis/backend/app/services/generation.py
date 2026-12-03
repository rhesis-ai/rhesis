import asyncio
import logging
from contextlib import nullcontext
from functools import partial
from typing import Any, AsyncGenerator, Dict, List, Optional, Tuple

import anyio
from fastapi import HTTPException
from sqlalchemy.orm import Session

from rhesis.backend.app.crud import source as source_crud
from rhesis.backend.app.crud.requirement import (
    get_requirement_descriptions,
    get_requirement_source_ids,
)
from rhesis.backend.app.database import temporary_project_scope
from rhesis.backend.app.models.user import User
from rhesis.backend.app.schemas.services import GenerationConfig, SourceData
from rhesis.backend.app.usage_attribution import with_usage_attribution
from rhesis.backend.app.utils.user_model_utils import resolve_model
from rhesis.sdk.services.extractor import SourceSpecification, SourceType
from rhesis.sdk.synthesizers import ConfigSynthesizer, Content

logger = logging.getLogger(__name__)


def get_source_specifications(
    sources: List[SourceData],
    db: Session,
    organization_id: str,
    user_id: str,
) -> List[SourceSpecification]:
    """
    Get SDK SourceSpecification objects from backend SourceData.

    Fetches source content from database and creates SDK-compatible objects.
    The source database ID is embedded in the metadata as '_source_id' for
    later tracking when tests are generated.

    Args:
        sources: List of SourceData with database IDs
        db: Database session
        organization_id: Organization ID for filtering
        user_id: User ID for filtering

    Returns:
        List of SDK SourceSpecification objects with embedded source IDs

    Raises:
        HTTPException: If source not found
    """
    if not sources:
        return []

    # Normalize to SourceData objects if needed
    if sources and isinstance(sources[0], dict):
        sources = [SourceData(**source) for source in sources]

    source_specifications = []

    for source_data in sources:
        # Fetch full source from database
        db_source = source_crud.get_source_with_content(
            db=db,
            source_id=source_data.id,
            organization_id=organization_id,
            user_id=user_id,
        )

        if not db_source:
            raise HTTPException(status_code=404, detail=f"Source {source_data.id} not found")

        # Skip sources with no content (would cause chunker to fail)
        if not db_source.content or not db_source.content.strip():
            logger.warning(
                f"Skipping source {source_data.id} ({db_source.title}) - no content available"
            )
            continue

        # Convert to SDK SourceSpecification with embedded source ID
        source_spec = SourceSpecification(
            name=db_source.title,
            description=db_source.description or f"Source: {db_source.title}",
            type=SourceType.TEXT,
            metadata={
                "content": db_source.content,
                "_source_id": str(source_data.id),  # Embed DB ID for tracking
            },
        )

        source_specifications.append(source_spec)

    return source_specifications


def validate_model_override(db: Session, user: User, model_id: Optional[str]) -> None:
    """Reject a per-request model override that is not in the caller's organization.

    Only the two interactive generate endpoints call this. ``resolve_model``
    itself falls back to the system default for an unknown id, which is what the
    streaming pipeline wants; a caller that named a model explicitly gets told
    the name was wrong instead. Reads the database, so it runs in a worker thread.
    """
    if not model_id:
        return

    from rhesis.backend.app.crud import model as model_crud

    if not model_crud.get_model(
        db=db, model_id=model_id, organization_id=str(user.organization_id)
    ):
        raise HTTPException(status_code=400, detail=f"Model {model_id} not found or not accessible")


def requirement_descriptions(
    db: Session, requirements: Optional[List[str]]
) -> Optional[Dict[str, str]]:
    """What each named requirement requires, from the stored requirements.

    A requirement name alone gets generic tests. The description (typically the
    acceptance criteria) is what the generated tests should exercise. Always the
    stored value: whatever a client sent in the field is replaced, not merged.
    """
    return get_requirement_descriptions(db, requirements or []) or None


def requirement_descriptions_in_project(
    db: Session,
    organization_id: str,
    user_id: str,
    project_id: str,
    requirements: Optional[List[str]],
) -> Optional[Dict[str, str]]:
    """``requirement_descriptions`` read under *project_id*.

    For a request whose project came in the body rather than the session scope:
    with no project bound, RLS hides every project-level requirement.
    """
    with temporary_project_scope(db, organization_id, user_id, project_id):
        return requirement_descriptions(db, requirements)


def grounding_sources(
    db: Session, sources: Optional[List[SourceData]], requirements: Optional[List[str]]
) -> List[SourceData]:
    """The sources passed in, plus every source linked to a requirement generated for."""
    explicit = list(sources or [])
    seen = {source.id for source in explicit}
    linked = [
        SourceData(id=source_id)
        for source_id in get_requirement_source_ids(db, requirements or [])
        if source_id not in seen
    ]
    return explicit + linked


def grounding_sources_in_project(
    db: Session,
    organization_id: str,
    user_id: str,
    project_id: str,
    sources: Optional[List[SourceData]],
    requirements: Optional[List[str]],
) -> List[SourceData]:
    """``grounding_sources`` read under *project_id*, as ``requirement_descriptions_in_project``."""
    with temporary_project_scope(db, organization_id, user_id, project_id):
        return grounding_sources(db, sources, requirements)


def _prepare_test_generation(
    db: Session,
    user: User,
    sources: Optional[List[SourceData]],
    model_id: Optional[str],
    requirements: Optional[List[str]],
    project_id: Optional[str],
) -> Tuple[Any, List[SourceSpecification], Optional[Dict[str, str]]]:
    """Every database read generation needs, in one worker-thread call.

    Source content is copied into plain ``SourceSpecification`` objects here, so
    nothing downstream lazy-loads back on the event loop.
    """
    org_id, user_id = str(user.organization_id), str(user.id)
    # A project sent in the body isn't bound to the session, and RLS would hide its rows.
    scope = (
        temporary_project_scope(db, org_id, user_id, project_id) if project_id else nullcontext()
    )
    with scope:
        source_specifications = get_source_specifications(
            sources=grounding_sources(db, sources, requirements),
            db=db,
            organization_id=org_id,
            user_id=user_id,
        )
        descriptions = requirement_descriptions(db, requirements)
    model = resolve_model(db, user, "generation", override=model_id)
    return model, source_specifications, descriptions


async def _synthesizer(
    db: Session,
    user: User,
    config: GenerationConfig,
    sources: Optional[List[SourceData]],
    model_id: Optional[str],
    content: Content,
    project_id: Optional[str],
) -> ConfigSynthesizer:
    # One hop off the loop for the source content and the model resolution.
    model, source_specifications, descriptions = await anyio.to_thread.run_sync(
        _prepare_test_generation, db, user, sources, model_id, config.requirements, project_id
    )
    return ConfigSynthesizer(
        config=config.model_copy(update={"requirement_descriptions": descriptions}),
        model=model,
        sources=source_specifications or None,
        content=content,
    )


async def _generate_all(synthesizer: ConfigSynthesizer, num_tests: int) -> List[Dict]:
    # with_usage_attribution: run_in_executor does not copy contextvars the
    # way asyncio.to_thread does, so the generation's token usage would emit
    # with no org bound and go unattributed.
    generate_func = with_usage_attribution(partial(synthesizer.generate, num_tests=num_tests))
    test_set = await asyncio.get_event_loop().run_in_executor(None, generate_func)
    return test_set.to_dict()["tests"]


async def generate_tests(
    db: Session,
    user: User,
    config: GenerationConfig,
    num_tests: int = 5,
    sources: Optional[List[SourceData]] = None,
    model_id: Optional[str] = None,
    content: Content = Content.QUESTIONS,
    project_id: Optional[str] = None,
) -> List[Dict]:
    """Generate questions, conversations or both, grounded on the sources passed and on
    those linked to the requirements.

    Raises:
        HTTPException: a source isn't found.
    """
    synthesizer = await _synthesizer(db, user, config, sources, model_id, content, project_id)
    return await _generate_all(synthesizer, num_tests)


async def generate_tests_stream(
    db: Session,
    user: User,
    config: GenerationConfig,
    num_tests: int = 5,
    sources: Optional[List[SourceData]] = None,
    model_id: Optional[str] = None,
    content: Content = Content.QUESTIONS,
    project_id: Optional[str] = None,
) -> AsyncGenerator[Dict[str, Any], None]:
    """Yield tests one by one as they parse from the LLM token stream.

    Grounded generation reads its sources chunk by chunk, so with any source the whole
    batch is generated first and yielded from that.
    """
    synthesizer = await _synthesizer(db, user, config, sources, model_id, content, project_id)
    if synthesizer.sources:
        for test in await _generate_all(synthesizer, num_tests):
            yield test
        return
    async for test in synthesizer.generate_stream(num_tests=num_tests):
        yield test
