"""CRUD operations for test results.

``_TEST_RESULT_RELATED_FIELDS`` is what ``TestResultDetail`` serializes -- the test run
(scoped to the four columns ``TestRunReference`` actually reads: the full row also carries
``attributes``, which holds the run's ``metric_plan`` snapshot, one entry per test x metric,
so joining it unscoped costs O(tests^2) bytes on a list query), the test, and the test's
prompt and requirement. All many-to-one, so eager-loading them in one query costs nothing;
without them a results list issues four queries per row.

``_TEST_RESULT_DERIVED_FIELDS`` loads exactly the counts/tags ``TestResultDetail`` actually
serializes: its own (``CountsMixin``/``TagsMixin``), plus ``test.prompt``'s and
``test.requirement``'s (``PromptReference``/``RequirementReference`` both carry
``counts``/``tags`` too). Counts come from ``batch_counts()``, which counts every row loaded
up to two hops deep in grouped queries; tags still load as rows.
``QueryBuilder.with_default_derived_field_loads()`` looks like the right tool here, but its tag
loads only cascade one hop from the root model -- prompt and requirement sit two hops down (via
``test``), so it never reaches them, and every row's prompt and requirement lazy-load these
individually (prompts are ~1:1 with tests, so this is what made a results list scale O(tests)
queries). The same auto-cascade also walks every one-hop many-to-one relation of ``TestResult``
looking for mixin targets and happens to land on ``organization`` and ``project`` too -- neither
of which ``TestResultDetail`` serializes at all -- joining both in and eager-loading their tags
for nothing. Listing exactly what's used avoids both problems.
"""

import uuid
from typing import Any, Dict, List, Optional, Tuple

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from rhesis.backend.app import models, schemas
from rhesis.backend.app.constants import ConversationSummaryKey
from rhesis.backend.app.models.entity_counts import batch_counts
from rhesis.backend.app.outcomes import Execution, Verdict
from rhesis.backend.app.utils.crud_utils import (
    _prepare_item_data,
    create_item,
    delete_item,
    get_item_detail,
    update_item,
)
from rhesis.backend.app.utils.query_utils import QueryBuilder, include

_TEST_RESULT_RELATED_FIELDS = (
    include(
        models.TestResult.test_run,
        cols=[
            models.TestRun.id,
            models.TestRun.nano_id,
            models.TestRun.project_id,
            models.TestRun.name,
        ],
    ),
    include(models.TestResult.test),
    include(models.TestResult.test, models.Test.prompt),
    include(models.TestResult.test, models.Test.requirement),
    include(models.TestResult.annotations),
)

_TEST_RESULT_DERIVED_FIELDS = (
    batch_counts(),
    include(models.TestResult._tags_relationship, models.TaggedItem.tag),
    include(
        models.TestResult.test,
        models.Test.prompt,
        models.Prompt._tags_relationship,
        models.TaggedItem.tag,
    ),
    include(
        models.TestResult.test,
        models.Test.requirement,
        models.Requirement._tags_relationship,
        models.TaggedItem.tag,
    ),
)


def get_test_result(
    db: Session,
    test_result_id: uuid.UUID,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Optional[models.TestResult]:
    """Get test_result with relationships (tags, test, test_run) eagerly loaded."""
    return get_item_detail(
        db,
        models.TestResult,
        test_result_id,
        organization_id=organization_id,
        user_id=user_id,
        related_fields=_TEST_RESULT_RELATED_FIELDS + _TEST_RESULT_DERIVED_FIELDS,
    )


def get_test_results(
    db: Session,
    skip: int = 0,
    limit: int = 10,
    sort_by: str = "created_at",
    sort_order: str = "desc",
    filter: str | None = None,
    organization_id: str | None = None,
    user_id: str | None = None,
    strip_conversation: bool = False,
) -> List[models.TestResult]:
    """Get test_results with relationships (tags, test, test_run) eagerly loaded.

    ``strip_conversation=True`` drops ``test_output.conversation_summary`` from each row
    in memory before it's returned -- that's the full multi-turn transcript (every turn's
    reasoning, message, response, tool calls), useful to a caller rendering a conversation
    view but dead weight on a results grid that only reads ``goal_evaluation``/``status``/
    ``test_configuration.goal``. Expunges the rows from the session before
    mutating so the change can never be flushed back to the database.
    """
    results = (
        QueryBuilder(db, models.TestResult)
        .with_related(*_TEST_RESULT_RELATED_FIELDS, *_TEST_RESULT_DERIVED_FIELDS)
        .with_organization_filter(organization_id)
        .with_visibility_filter(user_id)
        .with_odata_filter(filter)
        .with_sorting(sort_by, sort_order)
        .with_pagination(skip, limit)
        .all()
    )
    if strip_conversation:
        for result in results:
            db.expunge(result)
            if (
                isinstance(result.test_output, dict)
                and "conversation_summary" in result.test_output
            ):
                result.test_output = {
                    k: v for k, v in result.test_output.items() if k != "conversation_summary"
                }
    return results


def create_test_result(
    db: Session,
    test_result: schemas.TestResultCreate,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> models.TestResult:
    """Create test_result."""
    return create_item(db, models.TestResult, test_result, organization_id, user_id)


def insert_run_test_result(
    db: Session,
    test_result: schemas.TestResultCreate,
    organization_id: str,
    user_id: str | None = None,
) -> uuid.UUID:
    """Insert a result a test run produced and return its id, in one statement.

    Only for rows the run built itself. Unlike :func:`create_test_result` it neither checks
    the references nor reads the row back: the run resolved every id inside the
    organization, and needs only the id. Anything built from request input goes through
    :func:`create_test_result`.
    """
    data = _prepare_item_data(models.TestResult, test_result, organization_id, user_id)
    row = models.TestResult(**data)
    db.add(row)
    db.flush()
    return row.id


def scope_of_test_result(db: Session, test_result_id: uuid.UUID) -> Optional[Tuple[Any, Any]]:
    """``(organization_id, project_id)`` of a test result, or None when there is none."""
    row = db.execute(
        select(models.TestResult.organization_id, models.TestResult.project_id).where(
            models.TestResult.id == test_result_id
        )
    ).first()
    return (row[0], row[1]) if row else None


def update_test_result(
    db: Session,
    test_result_id: uuid.UUID,
    test_result: schemas.TestResultUpdate,
    organization_id: str | None = None,
    user_id: str | None = None,
) -> Optional[models.TestResult]:
    """Update test_result."""
    return update_item(db, models.TestResult, test_result_id, test_result, organization_id, user_id)


def delete_test_result(
    db: Session, test_result_id: uuid.UUID, organization_id: str, user_id: str
) -> Optional[models.TestResult]:
    return delete_item(
        db, models.TestResult, test_result_id, organization_id=organization_id, user_id=user_id
    )


def get_first_reported_version_info(
    db: Session,
    *,
    test_run_id: uuid.UUID,
    organization_id: Optional[str] = None,
) -> Optional[dict]:
    """Earliest ``test_output['version_info']`` recorded for a run, or None.

    First-wins rather than collecting every distinct value: a run targets one deployed
    system, so the set would almost always be a singleton and the UI would have to explain
    the rare case where it isn't. The per-result values stay on each TestResult either way.
    """
    query = (
        db.query(models.TestResult.test_output["version_info"])
        .filter(
            models.TestResult.test_run_id == test_run_id,
            # SQLAlchemy's JSONB ``?`` operator, not the removed dict.has_key
            models.TestResult.test_output.has_key("version_info"),
        )
        .order_by(models.TestResult.created_at.asc())
    )
    if organization_id:
        query = query.filter(models.TestResult.organization_id == organization_id)

    row = query.first()
    value = row[0] if row else None
    return value if isinstance(value, dict) and value else None


def get_stored_outputs_for_run(
    db: Session, test_run_id: uuid.UUID | str, organization_id: str | None = None
) -> Dict[str, Dict[str, Any]]:
    """Each test's stored ``test_output`` in a run, for a re-score to replay.

    A test can hold more than one result in a run; the newest wins.
    """
    query = db.query(models.TestResult.test_id, models.TestResult.test_output).filter(
        models.TestResult.test_run_id == uuid.UUID(str(test_run_id)),
        models.TestResult.deleted_at.is_(None),
        models.TestResult.test_output.isnot(None),
    )
    if organization_id:
        query = query.filter(models.TestResult.organization_id == uuid.UUID(str(organization_id)))
    rows = query.order_by(models.TestResult.created_at).all()
    return {str(test_id): output for test_id, output in rows}


def user_agent_test_result_exists(db: Session, organization_id: str) -> bool:
    """True when a test result against a non-example endpoint is visible in the session's
    current scope -- i.e. the user's own agent has been tested and there is data to review."""
    query = (
        db.query(models.TestResult.id)
        .join(
            models.TestConfiguration,
            models.TestResult.test_configuration_id == models.TestConfiguration.id,
        )
        .join(models.Endpoint, models.TestConfiguration.endpoint_id == models.Endpoint.id)
        .filter(
            models.TestResult.organization_id == organization_id,
            models.TestResult.deleted_at.is_(None),
            models.Endpoint.is_example.is_(False),
            models.Endpoint.deleted_at.is_(None),
        )
    )
    return bool(db.query(query.exists()).scalar())


def get_test_results_with_prompts(
    db: Session, test_result_ids: List[uuid.UUID]
) -> Dict[uuid.UUID, models.TestResult]:
    """Test results by id, with their test's prompt loaded."""
    if not test_result_ids:
        return {}
    rows = (
        db.query(models.TestResult)
        .options(include(models.TestResult.test, models.Test.prompt))
        .filter(models.TestResult.id.in_(test_result_ids))
        .all()
    )
    return {row.id: row for row in rows}


def get_trace_conversation_summary(db: Session, trace_id: str) -> Optional[List[Any]]:
    """The ``conversation_summary`` of the test result a trace's first root span points at,
    or None when that root points at no multi-turn test result in the session's scope.

    The first root is the earliest by start time, then id, as everywhere else a trace's
    first root is picked; a later root's link is not used."""
    result_id = (
        db.query(models.Trace.test_result_id)
        .filter(models.Trace.trace_id == trace_id, models.Trace.parent_span_id.is_(None))
        .order_by(models.Trace.start_time, models.Trace.id)
        .limit(1)
        .scalar()
    )
    if result_id is None:
        return None
    output = (
        db.query(models.TestResult.test_output).filter(models.TestResult.id == result_id).scalar()
    )
    summary = output.get(ConversationSummaryKey.SUMMARY) if isinstance(output, dict) else None
    return summary if isinstance(summary, list) and summary else None


def get_unjudged_results(
    db: Session, test_run_id: uuid.UUID, limit: int
) -> Tuple[List[Tuple[Any, int, Any, Optional[str]]], int]:
    """A run's results that ran but got no verdict, as ``(test_id, repeat_index,
    test_metrics, trace_id)``, at most *limit*, and how many there are."""
    result, trace = models.TestResult, models.Trace
    criteria = (
        result.test_run_id == test_run_id,
        result.verdict == Verdict.INCONCLUSIVE.value,
        result.execution == Execution.OK.value,
        result.deleted_at.is_(None),
    )
    total = db.scalar(select(func.count()).select_from(result).where(*criteria)) or 0
    first_trace = (
        select(func.min(trace.trace_id))
        .where(trace.test_result_id == result.id)
        .correlate(result)
        .scalar_subquery()
    )
    rows = db.execute(
        select(result.test_id, result.repeat_index, result.test_metrics, first_trace)
        .where(*criteria)
        .order_by(result.repeat_index, result.test_id)
        .limit(limit)
    ).all()
    return [tuple(row) for row in rows], total
