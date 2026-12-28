"""Inserting many rows must cost a few round trips, not one per row.

Two settings on ``Base`` decide this, and both are easy to undo by accident:

* ``eager_defaults=False`` keeps SQLAlchemy from adding RETURNING to every INSERT
  to read ``created_at`` and ``updated_at`` back.
* the id is generated in Python, so SQLAlchemy knows each row's primary key before
  it writes, which is what lets it send a batch as one statement.

Remove either and a flush of N rows silently becomes N round trips. Importing
Garak's largest probe went from 19,524 statements to 246 when both were in place,
and a worker doing that against a pooled database feels every one of them.
"""

import re
import uuid

from sqlalchemy import event
from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.utils.crud_utils import stage_item


def _count_statements(db: Session, pattern: str, work) -> int:
    """Run *work* and return how many statements matching *pattern* reached the driver."""
    seen = []

    def record(conn, cursor, statement, parameters, context, executemany):
        if re.search(pattern, statement, re.I):
            seen.append(statement)

    bind = db.get_bind()
    event.listen(bind, "before_cursor_execute", record)
    try:
        work()
    finally:
        event.remove(bind, "before_cursor_execute", record)
    return len(seen)


class TestBulkInsertsAreBatched:
    def test_every_model_is_configured_so_sqlalchemy_can_batch(self):
        """Checked on every mapper, not just one.

        A model that declares its own ``__mapper_args__`` replaces Base's rather
        than extending it, so it would drop ``eager_defaults`` without any error.
        """
        from rhesis.backend.app.models.base import Base

        no_eager, no_default = [], []
        for mapper in Base.registry.mappers:
            cls = mapper.class_
            if mapper.eager_defaults is not False:
                no_eager.append(cls.__name__)
            if "id" in mapper.columns and mapper.columns["id"].default is None:
                no_default.append(cls.__name__)

        assert no_eager == [], (
            f"{no_eager} have eager_defaults on, so every INSERT carries RETURNING "
            "and goes one row at a time. A model that sets its own __mapper_args__ "
            "must keep eager_defaults=False."
        )
        assert no_default == [], (
            f"{no_default} have no Python-side default for id, so SQLAlchemy must "
            "read each one back and cannot batch"
        )

    def test_staging_many_tests_costs_one_statement(
        self,
        test_db: Session,
        authenticated_user_id,
        test_org_id,
        test_organization,
        db_status,
        db_user,
    ):
        n = 50
        tests = [
            {"messages": [{"role": "user", "content": f"batched-{uuid.uuid4()}"}]} for _ in range(n)
        ]

        def work():
            for data in tests:
                stage_item(
                    db=test_db,
                    model=models.Test,
                    item_data=data,
                    organization_id=test_org_id,
                    user_id=authenticated_user_id,
                )
            test_db.flush()

        statements = _count_statements(test_db, r"INSERT INTO test\b", work)
        assert statements == 1, (
            f"{n} tests took {statements} INSERT statements; staging a batch and "
            "flushing it once should take 1"
        )

    def test_a_staged_row_knows_its_id_before_the_flush(
        self,
        test_db: Session,
        authenticated_user_id,
        test_org_id,
        test_organization,
        db_status,
        db_user,
    ):
        """Rows that reference each other are wired up before anything is written."""
        staged = stage_item(
            db=test_db,
            model=models.Test,
            item_data={
                "messages": [{"role": "user", "content": f"id-before-flush-{uuid.uuid4()}"}]
            },
            organization_id=test_org_id,
            user_id=authenticated_user_id,
        )
        assert staged.id is not None
        test_db.flush()
        assert test_db.query(models.Test).filter(models.Test.id == staged.id).one()
