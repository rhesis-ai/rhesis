"""Data retrieval utilities for test execution."""

import logging
from typing import TYPE_CHECKING, Any, List, Optional
from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app.models.test import Test
from rhesis.backend.app.utils.query_utils import include

logger = logging.getLogger(__name__)

if TYPE_CHECKING:
    from rhesis.backend.app.models.test_run import TestRun


def get_test(db: Session, test_id: str, organization_id: Optional[str] = None) -> Test:
    """A test to run. Raises ValueError when it is gone."""
    from rhesis.backend.app.utils.crud_utils import get_item_detail
    from rhesis.backend.app.utils.database_exceptions import ItemDeletedException

    try:
        test = get_item_detail(
            db,
            Test,
            UUID(test_id),
            organization_id=organization_id,
            related_fields=(
                include(Test.requirement),
                include(Test.topic),
            ),
            # Execution reads none of the tags or comment/task/file counts.
            derived_fields=False,
        )
    except ItemDeletedException:
        raise ValueError(f"Test with ID {test_id} has been deleted")
    if not test:
        raise ValueError(f"Test with ID {test_id} not found")
    return test


def load_test_files(db: Session, test_id: Any) -> List[Any]:
    """A test's files as references, in order. No bytes: text was extracted at upload."""
    from rhesis.backend.app.models.file import File
    from rhesis.backend.app.schemas.file import FileEntityType
    from rhesis.sdk.connector.types import FileReference

    try:
        files = (
            db.query(File)
            .filter(
                File.entity_id == test_id,
                File.entity_type == FileEntityType.TEST,
                File.deleted_at.is_(None),
            )
            .order_by(File.position)
            .all()
        )
        return [
            FileReference(
                id=str(f.id),
                filename=f.filename,
                content_type=f.content_type,
                size_bytes=f.size_bytes,
                content_hash=f.content_hash or "",
                storage_path=f.storage_path,
                extracted_text=f.extracted_text,
            )
            for f in files
            if f.storage_path  # only files already moved to storage
        ]
    except Exception as e:
        # Loud on purpose: the test still runs, without the files its author attached.
        logger.error(
            "Failed to load input files for test %s; it runs without them: %s",
            test_id,
            e,
            exc_info=True,
        )
        return []


def get_live_metric_backends(
    db: Session,
    tests: List[Test],
    test_run: Optional["TestRun"],
    organization_id: Optional[str] = None,
    user_id: Optional[str] = None,
) -> List[str]:
    """Backends of the metrics that judge *tests* right now."""
    from rhesis.backend.app.services.metric_scope import MetricScopes
    from rhesis.backend.app.services.run_models import metric_backends

    scopes = MetricScopes(
        db, organization_id, user_id, getattr(test_run, "test_set", None), test_run
    )
    return metric_backends(db, (s.subject for test in tests for s in scopes.for_test(test)))
