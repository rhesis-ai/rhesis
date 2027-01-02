"""Sends a metric defined in the customer's own code to the connector that holds it."""

import logging
from typing import Optional

logger = logging.getLogger(__name__)


def build_connector_metric_sender(
    project_id: Optional[str],
    environment: Optional[str],
    organization_id: Optional[str] = None,
):
    """Build an async callable that dispatches connector metrics via WebSocket RPC.

    Routing priority per metric call:

    1. **Project-scoped** (``ws:routing:{project_id}:{environment}``) when both
       ``project_id`` and ``environment`` are available.  Falls back to (2) on
       ``sdk_disconnected`` (e.g. the metric's connector runs in another
       environment).
    2. **Org-scoped** (``ws:metric:{organization_id}:{metric_name}``) when an
       ``organization_id`` is available.  Every connector that registers a
       ``@metric`` writes this route.

    Returns ``None`` when neither routing path is available, telling the
    evaluator to skip connector metrics.
    """
    if not (project_id and environment) and not organization_id:
        return None

    async def _send(metric_run_id, metric_name, inputs):
        from rhesis.backend.app.services.connector.rpc_client import get_rpc_client

        rpc = await get_rpc_client()

        if project_id and environment:
            result = await rpc.send_and_await_metric_result(
                project_id=project_id,
                environment=environment,
                metric_run_id=metric_run_id,
                metric_name=metric_name,
                inputs=inputs,
                timeout=30.0,
            )
            if result.get("error") != "sdk_disconnected" or not organization_id:
                return result
            logger.info(
                f"No project route for {project_id}:{environment}; "
                f"falling back to org-scoped dispatch for metric '{metric_name}'"
            )

        assert organization_id is not None
        return await rpc.send_and_await_metric_by_org(
            organization_id=organization_id,
            metric_run_id=metric_run_id,
            metric_name=metric_name,
            inputs=inputs,
            timeout=30.0,
        )

    return _send
