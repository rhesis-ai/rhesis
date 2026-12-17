"""Record what a request made under a branch's work, as the work's ``created`` items."""

import uuid
from typing import Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import DEV_WORK_INFO_KEY, WorkItemRole
from rhesis.backend.app.crud.dev_work import record_items
from rhesis.backend.app.services.dev_work.service import DISCARD_ORDER

#: Models whose new rows the work owns, so discard deletes them. Class names equal their
#: ``EntityType`` values.
CAPTURED_TYPES = frozenset(entity_type for entity_type, _ in DISCARD_ORDER)


def record_new_rows(
    session: Session, organization_id: Optional[str], project_id: Optional[str]
) -> None:
    """``after_flush``: record the rows this flush inserted under the request's work.

    Written on the flush's own connection, so the items commit or roll back with the rows.
    """
    dev_work_id = session.info.get(DEV_WORK_INFO_KEY)
    if not dev_work_id:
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
        dev_work_id=uuid.UUID(str(dev_work_id)),
        organization_id=organization_id,
        project_id=project_id,
        entities=entities,
        role=WorkItemRole.CREATED,
    )
