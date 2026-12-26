"""Test configuration retrieval and validation."""

from uuid import UUID

from sqlalchemy.orm import Session

from rhesis.backend.app.crud import test_configuration as test_configuration_crud
from rhesis.backend.app.error_handlers import UserFacingValueError
from rhesis.backend.app.models.test_configuration import TestConfiguration


def get_test_configuration(
    session: Session, test_configuration_id: str, organization_id: str | None = None
) -> TestConfiguration:
    """Retrieve and validate test configuration."""
    test_config = test_configuration_crud.get_test_configuration(
        session, test_configuration_id=UUID(test_configuration_id), organization_id=organization_id
    )

    if not test_config:
        raise UserFacingValueError(f"Test configuration {test_configuration_id} not found")

    if not test_config.test_set_id:
        raise UserFacingValueError(
            f"Test configuration {test_configuration_id} has no test set assigned"
        )

    return test_config
