"""Record what a request made under a session, as the session's ``created`` items."""

import uuid
from typing import Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import DEV_SESSION_INFO_KEY, EntityType, SessionItemRole
from rhesis.backend.app.crud.dev_session import record_items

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
    record_items(
        session.connection(),
        dev_session_id=uuid.UUID(str(dev_session_id)),
        organization_id=organization_id,
        project_id=project_id,
        entities=entities,
        role=SessionItemRole.CREATED,
    )
