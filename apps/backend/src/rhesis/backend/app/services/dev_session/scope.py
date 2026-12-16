"""Which group of work a request's new rows are recorded under (see ``capture``)."""

from typing import Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import DEV_SESSION_INFO_KEY


def bind_dev_session(db: Session, session_id: Optional[str]) -> None:
    """Name the group the request's new rows are recorded under."""
    if session_id:
        db.info[DEV_SESSION_INFO_KEY] = session_id
