"""A test set as CSV, in the columns the SDK writes and imports (``entities.records``)."""

import csv
import uuid
from io import StringIO
from typing import Optional

from sqlalchemy.orm import Session, joinedload

from rhesis.backend.app import models
from rhesis.backend.app.models.test import test_test_set_association
from rhesis.backend.app.services.test_spec import stored_spec
from rhesis.backend.app.utils.csv_safety import neutralize_formula
from rhesis.sdk.entities.records import csv_columns, row_of
from rhesis.sdk.entities.test import Test as SdkTest


def export_test_set_csv(db: Session, test_set_id: uuid.UUID, organization_id: str) -> Optional[str]:
    """The set's tests as CSV, oldest first, or None when none has anything to run."""
    tests = (
        db.query(models.Test)
        .options(joinedload(models.Test.topic), joinedload(models.Test.requirement))
        .join(test_test_set_association, test_test_set_association.c.test_id == models.Test.id)
        .filter(
            test_test_set_association.c.test_set_id == test_set_id,
            models.Test.organization_id == uuid.UUID(str(organization_id)),
            models.Test.deleted_at.is_(None),
        )
        .order_by(models.Test.created_at, models.Test.id)
        .all()
    )
    rows = []
    for test in tests:
        # Not validated: a stored test that breaks a rule still exports as it is.
        spec = stored_spec(test)
        if not spec.messages and spec.simulation is None:
            continue  # An Explorer topic marker, or a test with nothing to run
        rows.append(
            row_of(
                SdkTest.model_construct(
                    topic=test.topic.name if test.topic else None,
                    requirement=test.requirement.name if test.requirement else None,
                    messages=spec.messages,
                    simulation=spec.simulation,
                    expect=spec.expect,
                    metrics=spec.metrics,
                    language_code=test.language_code,
                    metadata=test.test_metadata or {},
                    test_parameters=test.test_parameters,
                )
            )
        )
    if not rows:
        return None
    columns = csv_columns(rows)
    output = StringIO()
    writer = csv.writer(output)
    writer.writerow(neutralize_formula(column) for column in columns)
    for row in rows:
        writer.writerow(neutralize_formula(row.get(column, "")) for column in columns)
    return output.getvalue()
