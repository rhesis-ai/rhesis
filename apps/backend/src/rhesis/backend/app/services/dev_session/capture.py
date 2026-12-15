"""Record what a request made under a session, as the session's ``created`` items."""

import uuid
from typing import Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import DEV_SESSION_INFO_KEY, EntityType, SessionItemRole
from rhesis.backend.app.crud.dev_session import get_dev_session, record_items
from rhesis.backend.app.services.dev_session.approval import require_approval_to_create

#: Models whose new rows a session owns; keep and discard act on them. Class names equal
#: their ``EntityType`` values.
CAPTURED_TYPES = frozenset(
    {
        EntityType.TEST_SET.value,
        EntityType.TEST.value,
        EntityType.METRIC.value,
        EntityType.REQUIREMENT.value,
        EntityType.SAVED_TARGET.value,
        EntityType.TEST_RUN.value,
        EntityType.TAG.value,
    }
)


def record_new_rows(
    session: Session, organization_id: Optional[str], project_id: Optional[str]
) -> None:
    """``after_flush``: record the rows this flush inserted under the request's session.

    Written on the flush's own connection, so the items commit or roll back with the rows.
    """
    dev_session_id = session.info.get(DEV_SESSION_INFO_KEY)
    if not dev_session_id:
        return
    entities = [
        (type(target).__name__, target.id)
        for target in session.new
        if type(target).__name__ in CAPTURED_TYPES and target.id is not None
    ]
    if not entities:
        return
    _require_approvals(session, dev_session_id, entities)
    record_items(
        session.connection(),
        dev_session_id=uuid.UUID(str(dev_session_id)),
        organization_id=organization_id,
        project_id=project_id,
        entities=entities,
        role=SessionItemRole.CREATED,
    )


def _require_approvals(session: Session, dev_session_id, entities: list) -> None:
    """A session in ``each_run`` or ``each_create`` mode needs an approval for what this
    flush made."""
    with session.no_autoflush:
        dev_session = get_dev_session(session, uuid.UUID(str(dev_session_id)))
        if dev_session is None:
            return
        runs = {entity_type == EntityType.TEST_RUN.value for entity_type, _ in entities}
        for test_runs in runs:
            require_approval_to_create(session, dev_session, test_runs)
