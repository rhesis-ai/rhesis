from typing import Optional

from rhesis.backend.app import models
from rhesis.backend.app.config.settings import get_job_limit_settings
from rhesis.backend.app.constants import ProjectAttributeKey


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
