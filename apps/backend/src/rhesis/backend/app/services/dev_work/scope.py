"""Which group of work a request's new rows are recorded under (see ``capture``)."""

from typing import Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.constants import DEV_WORK_INFO_KEY


def bind_dev_work(db: Session, work_id: Optional[str]) -> None:
    """Name the group the request's new rows are recorded under."""
    if work_id:
        db.info[DEV_WORK_INFO_KEY] = work_id
