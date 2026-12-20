from typing import Optional

from sqlalchemy.orm import Session

from rhesis.backend.app import models
from rhesis.backend.app.config.settings import get_job_limit_settings
from rhesis.backend.app.constants import ProjectAttributeKey
from rhesis.backend.app.crud.project import find_project


def resolve_evaluation_timeout(project: Optional[models.Project]) -> int:
    """Resolve the project's evaluation timeout against deployment limits.

    Missing or invalid overrides fall back to the server default.
    Valid project overrides are capped by MAX_EVALUATION_TIMEOUT.
    """
    limits = get_job_limit_settings()

    if project is None:
        return limits.evaluation_timeout

    attributes = project.attributes or {}
    override = attributes.get(ProjectAttributeKey.EVALUATION_TIMEOUT.value)

    if isinstance(override, bool) or not isinstance(override, int):
        return limits.evaluation_timeout

    if override <= 0:
        return limits.evaluation_timeout

    return min(override, limits.max_evaluation_timeout)


def resolve_project_evaluation_timeout(
    db: Session,
    project_id: Optional[str],
) -> int:
    """Resolve the evaluation timeout for a project in the current session scope."""
    project = find_project(db, str(project_id)) if project_id else None

    return resolve_evaluation_timeout(project)
