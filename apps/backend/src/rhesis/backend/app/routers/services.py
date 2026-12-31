import json
import logging

import anyio
from fastapi import Depends, HTTPException, Query, Response
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session
from starlette.background import BackgroundTask

from rhesis.backend.app.auth.feature_gates import require_embeddings_enabled
from rhesis.backend.app.auth.quota_gates import require_quota
from rhesis.backend.app.auth.user_utils import require_current_user_or_token
from rhesis.backend.app.database import get_db_with_tenant_variables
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
from rhesis.backend.app.quota import QuotaResource, hosted_pricing
from rhesis.backend.app.quota.enforcement import (
    QuotaExceededError,
    QuotaReservation,
    reserve_quota,
)
from rhesis.backend.app.quota.hosted_spend import hosted_spend
from rhesis.backend.app.routers.base import RhesisRouter
from rhesis.backend.app.schemas.services import (
    ExchangeRatesResponse,
    GenerateContentRequest,
    GenerateEmbeddingRequest,
    GenerateMultiTurnTestsRequest,
    GenerateMultiTurnTestsResponse,
    GenerateTestsRequest,
    GenerateTestsResponse,
    QueryMCPRequest,
    QueryMCPResponse,
    RecentActivitiesResponse,
    TestConfigRequest,
    TestConfigResponse,
    TestPipelineRequest,
)
from rhesis.backend.app.services.activities import RecentActivitiesService
from rhesis.backend.app.services.generation import (
    generate_multiturn_tests,
    generate_tests,
    validate_model_override,
)
from rhesis.backend.app.services.github import (
    InvalidGitHubURL,
    RepositoryTooLarge,
    read_repo_contents,
)
from rhesis.backend.app.services.test_config_generator import TestConfigGeneratorService
from rhesis.backend.app.services.test_generation_pipeline import (
    test_generation_pipeline_stream,
)
from rhesis.backend.app.services.tool.mcp import (
    handle_mcp_exception,
    query_mcp,
)
from rhesis.backend.app.utils.execution_validation import validate_generation_model
from rhesis.backend.app.utils.model_errors import (
    EmbeddingProviderNotConfigured,
    ModelConfigurationError,
    describe_model_error,
    provider_status,
)
from rhesis.backend.app.utils.rate_limit import (
    GENERATION_RATE_LIMIT,
    INFERENCE_RATE_LIMIT,
    PROBE_RATE_LIMIT,
)
from rhesis.sdk.context import EndpointContext
from rhesis.sdk.models.base import ModelCallRefused
from rhesis.sdk.models.providers.native import USAGE_HEADER

logger = logging.getLogger(__name__)

router = RhesisRouter(
    prefix="/services",
    tags=["services"],
    responses={404: {"description": "Not found"}},
    dependencies=[Depends(require_current_user_or_token)],
    resource="service",
)


#: Attribute names an LLM provider hangs its HTTP status on. No single name
#: covers them: litellm and the OpenAI SDK use ``status_code``, aiohttp (raised
#: by RhesisEmbedder) uses ``status``, google-api-core uses ``code`` -- last,
#: because aiohttp also keeps ``code`` as a deprecated alias.
def _model_call_failure(error: Exception, *, context: str, summary: str) -> HTTPException:
    """Split a model failure into "the provider said no" and "we broke".

    A provider that answered with an HTTP status said the one thing the caller
    can act on -- invalid api key, unknown model, context length exceeded, rate
    limit exceeded -- and none of that text is ours to hide. A failure carrying
    no provider status is our own bug: a traceback in the log and a masked 500,
    not a 400 that blames the caller for it.
    """
    status = provider_status(error)
    if status is None:
        return internal_error(error, context=context)
    logger.warning("%s: model provider returned %s: %s", context, status, error)
    return HTTPException(status_code=400, detail=f"{summary}: {describe_model_error(error)}")


def _handle_generation_error(error: Exception) -> None:
    """
    Handle errors during test generation with appropriate HTTP responses.

    Centralizes error handling for generation endpoints.

    Args:
        error: The exception that occurred

    Raises:
        HTTPException: With appropriate status code and message
    """
    from rhesis.backend.app.utils.execution_validation import handle_execution_error

    # Convert the error to HTTPException and raise it
    http_exception = handle_execution_error(error, operation="generate tests", purpose="generation")
    raise http_exception


async def _reserve_test_generation(
    db: OffLoopSession, tenant_context, org: Organization, num_tests: int
) -> QuotaReservation:
    """Claim *num_tests* of the org's test generation quota before generating."""
    organization_id, _ = tenant_context
    return await anyio.to_thread.run_sync(
        reserve_quota, db, str(organization_id), org, QuotaResource.TEST_GENERATION, num_tests
    )


def _is_test_event(chunk: bytes) -> bool:
    """Whether a pipeline NDJSON line is a generated test."""
    return json.loads(chunk).get("type") == "test"


@router.get("/exchange-rates", response_model=ExchangeRatesResponse)
async def get_exchange_rates(
    current_user: User = Depends(require_current_user_or_token),
):
    """Rates for showing stored costs in another currency.

    Public to any signed-in user rather than scoped to a tenant: these are
    published central-bank figures, identical for everyone, and the caller has
    already been told its own organization's preferred currency by the settings
    it fetched. Cached for a day in process, so this is a dictionary read
    almost every time.
    """
    from rhesis.backend.app.constants_currency import BASE_CURRENCY
    from rhesis.backend.app.services.exchange_rate import get_rates_async

    snapshot = await get_rates_async()
    return ExchangeRatesResponse(
        base=BASE_CURRENCY.value,
        rates=snapshot.rates,
        as_of=snapshot.as_of,
    )


@router.get("/github/contents", dependencies=[per_user_rate_limit(PROBE_RATE_LIMIT)])
def get_github_contents(repo_url: str):
    """
    Get the contents of a public GitHub repository.

    Args:
        repo_url: An https://github.com/<owner>/<repo> URL, optionally with
            /tree/<branch>/<subfolder>

    Returns:
        str: The contents of the repository
    """
    try:
        return read_repo_contents(repo_url)
    except (InvalidGitHubURL, RepositoryTooLarge) as e:
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        # GitHub's own answers never reach here: read_repo_contents swallows a
        # failed download and returns "". What is left is ours -- temp directory,
        # disk, decoding -- so it is a masked 500, not a 400 blaming the caller.
        raise internal_error(e, context=f"reading GitHub contents for {repo_url}") from e


def _resolve_content_generation_model(db: Session, current_user: User):
    """Resolve the caller's generation model. Reads the database, so it runs off the loop."""
    from rhesis.backend.app.utils.user_model_utils import resolve_model

    return resolve_model(db, current_user, "generation")


@router.post("/generate/content", dependencies=[per_user_rate_limit(INFERENCE_RATE_LIMIT)])
async def generate_content_endpoint(
    request: GenerateContentRequest,
    http_response: Response,
    db: OffLoopSession = Depends(get_off_loop_tenant_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Generate text using LLM with optional OpenAI-wrapped JSON schema for structured output.

    The schema parameter MUST be in OpenAI-wrapped format. This format is compatible
    with multiple LLM providers (OpenAI, Vertex AI, etc.) and enables type-safe
    structured generation without requiring Pydantic model definitions.

    Args:
        request: Contains prompt, optional OpenAI-wrapped JSON schema for structured output,
            and optional temperature and output limit.

    Returns:
        str or dict: Raw text if no schema provided, validated dict if schema is provided

    Schema Format (Required):
        The schema must be wrapped in OpenAI's structured output format:
        ```python
        {
            "prompt": "Generate a person's info",
            "schema": {
                "type": "json_schema",
                "json_schema": {
                    "name": "PersonInfo",
                    "schema": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "age": {"type": "number"}
                        },
                        "required": ["name", "age"],
                        "additionalProperties": false
                    },
                    "strict": true
                }
            }
        }
        ```

    Note: Plain JSON schemas are not supported. The schema must include the
    "type": "json_schema" wrapper with name, schema, and strict fields.

    Usage forwarding: this endpoint has two kinds of caller. A developer (or
    any HTTP client) can call it directly with their own API key -- in that
    case `current_user` here is the real org to bill, and the normal
    accrual wired by `resolve_model` covers it with no extra work
    needed. It's also reached indirectly, via `RhesisLLM` acting
    as a relay: a self-hosted deployment's own "Rhesis" model
    delegating out to this platform instance, or (for SaaS-direct
    customers) this same deployment calling itself in a loopback. For that
    second case, whoever originated the call already resolved the
    *calling* org and wants its own local usage counter to reflect this
    request too -- accrual here (against `current_user`, the delegation
    identity) and accrual there (against the calling org) are two separate,
    legitimate books, not a duplicate of the same one, so both proceed:
    this handler accrues normally *and* additionally captures the usage and
    forwards it via the ``X-Rhesis-Usage`` response header (not the body --
    the body's contract is bare content, str or a schema-validated dict,
    and embedding usage there would collide with dict-shaped content or
    require a schema-breaking envelope). ``RhesisLLM.create_completion()``
    reads that header and emits it through its own ``on_usage`` when
    present; a direct/curl caller has no such reader and simply never sees
    the header, which is fine -- their accrual already happened here.
    """
    try:
        model = await anyio.to_thread.run_sync(_resolve_content_generation_model, db, current_user)

        captured_usage: dict = {}
        has_on_usage = hasattr(model, "on_usage")
        original_on_usage = model.on_usage if has_on_usage else None

        def _capture_and_forward(usage: dict) -> None:
            # Sum rather than `dict.update()`: if `on_usage` ever fires more
            # than once for a single call, `update()` would replace the
            # running totals with the latest emission instead of adding to
            # them, undercounting what gets forwarded via the header.
            for key, value in usage.items():
                captured_usage[key] = captured_usage.get(key, 0) + value
            if original_on_usage:
                original_on_usage(usage)

        if has_on_usage:
            model.on_usage = _capture_and_forward

        try:
            options = {"temperature": request.temperature, "max_tokens": request.max_output_tokens}
            result = await model.a_generate(
                request.prompt,
                schema=request.schema_,
                **{name: value for name, value in options.items() if value is not None},
            )
        finally:
            # Restore the original callback: `model` is a fresh instance
            # resolved for this request today, but this handler must not
            # assume that stays true. Leaving the override in place on a
            # model that outlives the request (e.g. a future caching layer)
            # would nest a new `_capture_and_forward` on every reuse, firing
            # `original_on_usage` once per layer of nesting per real event.
            if has_on_usage:
                model.on_usage = original_on_usage

        if captured_usage:
            http_response.headers[USAGE_HEADER] = json.dumps(captured_usage)

        return result
    except (HTTPException, ModelCallRefused):
        raise
    except ModelConfigurationError as e:
        # Written for this caller: names their model and what to change in the
        # Models page.
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise _model_call_failure(
            e, context="generating content", summary="Failed to generate content"
        ) from e


@router.post(
    "/generate/embedding",
    dependencies=[
        Depends(require_embeddings_enabled),
        per_user_rate_limit(INFERENCE_RATE_LIMIT),
    ],
)
def generate_embedding_endpoint(
    request: GenerateEmbeddingRequest,
    db: Session = Depends(get_tenant_db_session),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Generate an embedding for a given text using the user's configured embedding model.

    Args:
        request: The request containing the text to embed
        db: The database session
        current_user: The current authenticated user
    """
    try:
        from rhesis.backend.app.utils.user_model_utils import resolve_embedder
        from rhesis.sdk.models.providers.native import RhesisEmbedder

        embedder = resolve_embedder(db, current_user)
        if isinstance(embedder, RhesisEmbedder):
            raise EmbeddingProviderNotConfigured(
                "Embedding model resolved to the Rhesis native provider, which would call "
                "this endpoint recursively. Set DEFAULT_EMBEDDING_MODEL to an actual "
                "provider (e.g. vertex_ai/text-embedding-005)."
            )
        hosted_model = hosted_pricing.hosted_embedding_model(embedder)
        if hosted_model:
            org_id = str(current_user.organization_id)
            hosted_spend.apply_plan(db.get(Organization, current_user.organization_id))
            hosted_spend.check_capacity(org_id)
            # Before the call, as for LLM calls, so concurrent requests aren't invisible.
            hosted_spend.record_input(hosted_model, request.text, org_id)
        return embedder.generate(text=request.text)
    except (HTTPException, ModelCallRefused):
        raise
    except EmbeddingProviderNotConfigured as e:
        # This deployment's DEFAULT_EMBEDDING_MODEL, not a bad request from this
        # caller — no client-side fix makes it succeed, so it stays a 500. The
        # setting name belongs in the log, not the response.
        raise internal_error(
            e,
            context="generating embedding",
            public_detail="No embedding model is configured for this deployment.",
        ) from e
    except ModelConfigurationError as e:
        # Written for this caller: names their model and what to change in the
        # Models page.
        raise HTTPException(status_code=400, detail=str(e)) from e
    except Exception as e:
        raise _model_call_failure(
            e, context="generating embedding", summary="Failed to generate embedding"
        ) from e


@router.post(
    "/generate/tests",
    response_model=GenerateTestsResponse,
    dependencies=[per_user_rate_limit(GENERATION_RATE_LIMIT)],
)
async def generate_tests_endpoint(
    request: GenerateTestsRequest,
    db: OffLoopSession = Depends(get_off_loop_tenant_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
    _validate_model=Depends(validate_generation_model),
    _quota_gate: Organization = Depends(require_quota(QuotaResource.TEST_GENERATION)),
):
    """
    Generate test cases using the prompt synthesizer.

    Args:
        request: The request containing the prompt, number of tests, and optional sources
            - sources contains SourceData with id
            (name, description, content will be fetched from DB)
        db: Database session
        tenant_context: Tenant context containing organization_id and user_id
        current_user: Current authenticated user

    Returns:
        GenerateTestsResponse: The generated test cases
    """
    reservation = None
    tests = []
    try:
        # config.requirements is enforced by GenerationConfig, so it arrives non-empty.

        # Validate per-request model override exists and belongs to user's org
        model_id_str = str(request.model_id) if request.model_id else None
        await anyio.to_thread.run_sync(validate_model_override, db, current_user, model_id_str)

        reservation = await _reserve_test_generation(
            db, tenant_context, _quota_gate, request.num_tests
        )
        tests = await generate_tests(
            db=db,
            user=current_user,
            config=request.config,
            num_tests=request.num_tests,
            sources=request.sources,
            model_id=model_id_str,
        )

        # Return Pydantic model - FastAPI handles serialization
        return GenerateTestsResponse(tests=tests)
    except (HTTPException, QuotaExceededError, ModelCallRefused):
        raise
    except Exception as e:
        _handle_generation_error(e)
    finally:
        if reservation is not None:
            await anyio.to_thread.run_sync(reservation.settle, db, len(tests))


@router.post(
    "/generate/multiturn-tests",
    response_model=GenerateMultiTurnTestsResponse,
    dependencies=[per_user_rate_limit(GENERATION_RATE_LIMIT)],
)
async def generate_multiturn_tests_endpoint(
    request: GenerateMultiTurnTestsRequest,
    db: OffLoopSession = Depends(get_off_loop_tenant_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
    _validate_model=Depends(validate_generation_model),
    _quota_gate: Organization = Depends(require_quota(QuotaResource.TEST_GENERATION)),
):
    """
    Generate multi-turn test cases using the MultiTurnSynthesizer.

    Multi-turn tests include structured prompts with goals, instructions, and restrictions
    for testing LLM agents across multiple conversation turns.

    Args:
        request: The request containing the generation prompt and optional parameters
            - generation_prompt: Description of what to test
            - requirements: Optional list of requirement names the tests must target
            - categories: Optional list of categories (e.g., "Harmful", "Harmless")
            - topics: Optional list of topics
            - num_tests: Number of tests to generate (default: 5)
        db: Database session
        tenant_context: Tenant context containing organization_id and user_id
        current_user: Current authenticated user

    Returns:
        GenerateMultiTurnTestsResponse: The generated multi-turn test cases
    """
    reservation = None
    generated = []
    try:
        # Validate per-request model override exists and belongs to user's org
        model_id_str = str(request.model_id) if request.model_id else None
        await anyio.to_thread.run_sync(validate_model_override, db, current_user, model_id_str)
        reservation = await _reserve_test_generation(
            db, tenant_context, _quota_gate, request.num_tests
        )

        config = {
            "generation_prompt": request.generation_prompt,
            "requirements": request.requirements,
            "categories": request.categories,
            "topics": request.topics,
        }

        test_cases = await generate_multiturn_tests(
            db=db,
            user=current_user,
            config=config,
            num_tests=request.num_tests,
            model_id=model_id_str,
        )
        # test_cases is a TestSet dict with a "tests" key containing the array
        generated = test_cases.get("tests", [])
        return {"tests": generated}
    except (HTTPException, QuotaExceededError, ModelCallRefused):
        raise
    except Exception as e:
        _handle_generation_error(e)
    finally:
        if reservation is not None:
            await anyio.to_thread.run_sync(reservation.settle, db, len(generated))


@router.post("/generate/test_pipeline", dependencies=[per_user_rate_limit(GENERATION_RATE_LIMIT)])
def test_pipeline_endpoint(
    request: TestPipelineRequest,
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
    _quota_gate: Organization = Depends(require_quota(QuotaResource.TEST_GENERATION)),
):
    """Stream config and test generation as NDJSON events."""
    organization_id, _ = tenant_context
    model_id_str = str(request.model_id) if request.model_id else None

    async def _stream():
        generated = 0
        try:
            async for chunk in test_generation_pipeline_stream(
                db=db,
                user=current_user,
                prompt=request.prompt,
                organization_id=organization_id,
                project_id=(str(request.project_id) if request.project_id else None),
                previous_messages=request.previous_messages,
                test_type=request.test_type,
                num_tests=request.num_tests,
                sources=request.sources,
                model_id=model_id_str,
                config=request.config,
            ):
                generated += _is_test_event(chunk)
                yield chunk
        finally:
            await anyio.to_thread.run_sync(reservation.settle, db, generated)

    # Before the 200 is sent, so a request that does not fit still gets a 402.
    reservation = reserve_quota(
        db, str(organization_id), _quota_gate, QuotaResource.TEST_GENERATION, request.num_tests
    )
    try:
        # The background task releases the claim if the stream never started;
        # once the stream's own finally has settled it, this is a no-op.
        return StreamingResponse(
            _stream(),
            media_type="application/x-ndjson",
            background=BackgroundTask(reservation.settle, db, 0),
        )
    except BaseException:
        reservation.settle(db, 0)
        raise


@router.post(
    "/generate/test_config",
    response_model=TestConfigResponse,
    dependencies=[per_user_rate_limit(GENERATION_RATE_LIMIT)],
)
async def generate_test_config(
    request: TestConfigRequest,
    db: OffLoopSession = Depends(get_off_loop_tenant_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
    _quota_gate: Organization = Depends(require_quota(QuotaResource.TEST_GENERATION)),
):
    """
    Generate test configuration JSON based on user description.

    This endpoint:
    1. Fetches all requirements from the database (filtered by organization)
    2. Optionally fetches project details if project_id is provided
    3. Sends the requirements and project context to the LLM and asks it to select
       relevant ones based on the prompt
    4. LLM generates topics and test categories

    Args:
        request: Contains prompt (description) for test configuration generation,
            and optional project_id to include project context
        db: Database session (injected)
        tenant_context: Organization and user context (injected)
        current_user: Current authenticated user (injected)

    Returns:
        TestConfigResponse: JSON containing LLM-selected requirements (from database), and
            LLM-generated topics and test categories, each with name and description fields
    """
    try:
        organization_id, user_id = tenant_context

        logger.info(
            f"Test config generation request for prompt: {request.prompt[:100]}... "
            f"for organization: {organization_id}"
        )

        # Constructing the service resolves the caller's generation model, which
        # reads the database -- hence the thread hop.
        service = await anyio.to_thread.run_sync(TestConfigGeneratorService, db, current_user)
        result = await service.generate_config(
            request.prompt,
            organization_id=organization_id,
            project_id=str(request.project_id) if request.project_id else None,
            previous_messages=request.previous_messages,
        )

        logger.info("Test config generation successful")
        return result
    except (QuotaExceededError, ModelCallRefused):
        raise
    except ValueError as e:
        from rhesis.backend.app.utils.execution_validation import (
            handle_execution_error,
        )

        logger.warning(f"Invalid request for test config generation: {str(e)}")
        http_exception = handle_execution_error(
            e, operation="generate test configuration", purpose="generation"
        )
        raise http_exception
    except Exception as e:
        raise internal_error(e, context="generating test configuration") from e


@router.post(
    "/mcp/query",
    response_model=QueryMCPResponse,
    dependencies=[per_user_rate_limit(GENERATION_RATE_LIMIT)],
)
async def query_mcp_server(
    request: QueryMCPRequest,
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
    _validate_model=Depends(validate_generation_model),
):
    """
    Execute arbitrary tasks on an MCP server with full flexibility.

    Unlike /search and /extract, this endpoint handles any MCP task with
    custom prompts and returns detailed execution traces. Use this for
    complex operations like creating, updating, or analyzing content.

    Args:
        request: QueryMCPRequest with query, server_name, optional system_prompt and max_iterations

    Returns:
        QueryMCPResponse with result and execution history

    Raises:
        HTTPException: 500 error if task execution fails

    Examples:
        # Create content
        {"query": "Create a page titled 'Q1 Planning'", "server_name": "notion"}

        # Custom agent behavior
        {
            "query": "Analyze authentication issues",
            "server_name": "github",
            "system_prompt": "You are a security analyst...",
            "max_iterations": 15
        }
    """
    try:
        organization_id, user_id = tenant_context
        ctx = EndpointContext(
            organization_id=organization_id,
            user_id=user_id,
            _db_factory=get_db_with_tenant_variables,
        )
        result = await query_mcp(
            query=request.query,
            tool_id=request.tool_id,
            ctx=ctx,
            system_prompt=request.system_prompt,
            max_iterations=request.max_iterations,
        )
        return result
    except (QuotaExceededError, ModelCallRefused):
        raise
    except Exception as e:
        raise handle_mcp_exception(e, "query") from e


@router.get("/recent-activities", response_model=RecentActivitiesResponse)
def get_recent_activities(
    limit: int = Query(default=50, ge=1, le=200),
    db: Session = Depends(get_tenant_db_session),
    tenant_context=Depends(get_tenant_context),
    current_user: User = Depends(require_current_user_or_token),
):
    """
    Get recent activities across all trackable entities.

    Returns a unified timeline of CREATE/UPDATE/DELETE operations
    with complete entity details and user information for entities
    that inherit ActivityTrackableMixin.

    Args:
        limit: Maximum number of activities to return (default 50, max 200)
        db: Database session (injected)
        tenant_context: Organization and user context (injected)
        current_user: Current authenticated user (injected)

    Returns:
        RecentActivitiesResponse containing list of activities and total count
    """
    try:
        organization_id, user_id = tenant_context
        service = RecentActivitiesService()
        result = service.get_recent_activities(db=db, organization_id=organization_id, limit=limit)
        return RecentActivitiesResponse(**result)
    except Exception as e:
        raise internal_error(e, context="retrieving recent activities") from e
