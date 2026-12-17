"""The sender a run's evaluator calls connector metrics through."""

import logging
from typing import Optional

logger = logging.getLogger(__name__)


def connector_metric_sender(
    project_id: Optional[str],
    environment: Optional[str],
    organization_id: Optional[str] = None,
):
    """An async callable that sends connector metrics over WebSocket RPC.

    Project-scoped (``ws:routing:{project_id}:{environment}``) when both are known, falling
    back to the org-scoped route (``ws:metric:{organization_id}:{metric_name}``, which every
    connector registering a ``@metric`` writes) on ``sdk_disconnected``. None when neither
    route is known, so the evaluator skips connector metrics.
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
