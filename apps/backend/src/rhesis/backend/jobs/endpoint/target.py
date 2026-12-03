"""Target factory for endpoint exploration tasks.

Provides ``make_target_factory`` — returns a callable
``(endpoint_id) -> BackendEndpointTarget`` for use with
``ExploreEndpointTool`` in Celery task contexts.

The caller is responsible for managing the DB session lifetime;
the factory closes over an already-open session: it loads the endpoint and
writes each turn's trace as it comes.
"""

from __future__ import annotations

import logging
from typing import TYPE_CHECKING, Callable
from uuid import UUID

if TYPE_CHECKING:
    from sqlalchemy.orm import Session

    from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget

logger = logging.getLogger(__name__)


def make_target_factory(
    org_id: str,
    user_id: str,
    db: "Session",
    project_id: str | None = None,
) -> Callable[[str], "BackendEndpointTarget"]:
    """Return a factory that creates ``BackendEndpointTarget`` instances.

    Args:
        org_id: Organization UUID string for tenant isolation.
        user_id: User UUID string for tenant isolation.
        db: An open SQLAlchemy session.  The caller must keep this session
            alive for the entire duration of the exploration (i.e. until
            all ``send_message`` calls on the returned targets complete).
        project_id: Project UUID string for tenant isolation.

    Returns:
        A callable ``(endpoint_id: str) -> BackendEndpointTarget``.
    """
    from rhesis.backend.app.crud.endpoint import get_endpoint
    from rhesis.backend.jobs.execution.penelope_target import BackendEndpointTarget

    def factory(endpoint_id: str) -> BackendEndpointTarget:
        endpoint = get_endpoint(db, UUID(str(endpoint_id)), org_id, None)
        if endpoint is None:
            raise ValueError(f"Endpoint {endpoint_id} not found or not accessible")
        return BackendEndpointTarget(
            endpoint=endpoint,
            organization_id=org_id,
            user_id=str(user_id),
            project_id=project_id,
            raise_transient=False,
            trace_db=db,
        )

    return factory
