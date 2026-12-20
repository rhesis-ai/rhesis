import pytest
from pydantic import ValidationError

from rhesis.backend.app.schemas.project import ProjectCreate, ProjectUpdate


@pytest.mark.parametrize("schema", [ProjectCreate, ProjectUpdate])
@pytest.mark.parametrize("timeout", [1, 600, 1200, 3600, 3601, 7200])
def test_valid_evaluation_timeout(schema, timeout):
    project = schema(
        name="Test project",
        attributes={"evaluation_timeout": timeout},
    )

    assert project.attributes == {"evaluation_timeout": timeout}


@pytest.mark.parametrize("schema", [ProjectCreate, ProjectUpdate])
@pytest.mark.parametrize("timeout", [0, -1, True, False, "600", 1.5])
def test_invalid_evaluation_timeout(schema, timeout):
    with pytest.raises(ValidationError, match="positive integer"):
        schema(
            name="Test project",
            attributes={"evaluation_timeout": timeout},
        )


@pytest.mark.parametrize("schema", [ProjectCreate, ProjectUpdate])
@pytest.mark.parametrize(
    "attributes",
    [None, {}, {"evaluation_timeout": None}, {"other_setting": True}],
)
def test_evaluation_timeout_inherits_default(schema, attributes):
    project = schema(
        name="Test project",
        attributes=attributes,
    )

    assert project.attributes == attributes


def test_preserves_other_project_attributes():
    attributes = {
        "evaluation_timeout": 1200,
        "trace_sampling_rate": 0.5,
        "conversation_quiet_seconds": 300,
    }

    project = ProjectUpdate(attributes=attributes)

    assert project.attributes == attributes
