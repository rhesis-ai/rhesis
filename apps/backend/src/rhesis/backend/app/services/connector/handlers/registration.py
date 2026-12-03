"""Registration message handler for SDK WebSocket connections."""

import logging
from typing import AbstractSet, Any, Dict, List, Optional

from sqlalchemy.orm import Session

from rhesis.backend.app.crud.endpoint import sdk_endpoint_ids
from rhesis.backend.app.services.connector.schemas import (
    REGISTERED_ENDPOINT_IDS,
    RegisterMessage,
)

logger = logging.getLogger(__name__)


def _endpoint_ids(
    db: Session, project_id: str, environment: str, functions_data: List[Dict[str, Any]]
) -> Optional[Dict[str, str]]:
    """Each registered function's endpoint id, which the SDK stamps on its traces. None
    when they can't be read: the reply then leaves them out and the SDK keeps its map."""
    names = [f.get("name") for f in functions_data if f.get("name")]
    try:
        return sdk_endpoint_ids(db, project_id, environment, names)
    except Exception as e:
        logger.warning(f"Could not read SDK endpoint ids: {e}")
        return None


def _with_endpoint_ids(
    reply: Dict[str, Any], endpoint_ids: Optional[Dict[str, str]]
) -> Dict[str, Any]:
    if endpoint_ids is not None:
        reply[REGISTERED_ENDPOINT_IDS] = endpoint_ids
    return reply


#: Versions that say nothing: every SDK before the fix sent "0.4.2", and a source checkout
#: without package metadata sends "0.0.0".
UNREPORTED_SDK_VERSIONS = frozenset({"0.4.2", "0.0.0"})


def reported_sdk_version(version: str) -> Optional[str]:
    """The SDK version a connector registered with, or None when it didn't really say."""
    return None if version in UNREPORTED_SDK_VERSIONS else version


class RegistrationHandler:
    """Handles SDK registration messages and endpoint synchronization."""

    async def handle_register_message(
        self,
        project_id: str,
        environment: str,
        message: Dict[str, Any],
        db: Optional[Session] = None,
        organization_id: Optional[str] = None,
        user_id: Optional[str] = None,
        served_functions: AbstractSet[str] = frozenset(),
        served_metrics: AbstractSet[str] = frozenset(),
    ) -> Dict[str, Any]:
        """
        Handle registration message from SDK.

        Args:
            project_id: Project identifier
            environment: Environment name
            message: Registration message
            db: Optional database session for metadata updates
            organization_id: Optional organization ID for metadata updates
            user_id: Optional user ID for metadata updates
            served_functions: Functions a connection still serves in this project
                and environment; their endpoints stay active
            served_metrics: Metrics a connection still serves in the project

        Returns:
            Response message with sync stats
        """
        try:
            logger.info("=== HANDLE REGISTER MESSAGE ===")
            logger.info(f"Project ID: {project_id}")
            logger.info(f"Environment: {environment}")
            logger.info(f"Organization ID: {organization_id}")
            logger.info(f"User ID: {user_id}")
            logger.info(f"DB session provided: {db is not None}")
            logger.info(f"Raw message: {message}")

            reg_msg = RegisterMessage(**message)
            metrics_data = message.get("metrics", [])
            logger.info(
                f"Processed registration from {project_id}:{environment} "
                f"(SDK v{reg_msg.sdk_version}, {len(reg_msg.functions)} functions, "
                f"{len(metrics_data)} metrics)"
            )

            # Sync metadata if database session provided
            if db and organization_id and user_id:
                functions_data = message.get("functions", [])
                logger.info(f"Calling sync_function_endpoints with {len(functions_data)} functions")
                logger.info(f"Functions data: {functions_data}")

                stats: Dict[str, Any] = await self._sync_function_endpoints(
                    db=db,
                    project_id=project_id,
                    environment=environment,
                    functions_data=functions_data,
                    organization_id=organization_id,
                    user_id=user_id,
                    still_served=served_functions,
                    sdk_version=reported_sdk_version(reg_msg.sdk_version),
                )
                logger.info(f"sync_function_endpoints returned: {stats}")
                endpoint_ids: Optional[Dict[str, str]] = _endpoint_ids(
                    db, project_id, environment, functions_data
                )

                # Sync SDK metrics
                if metrics_data:
                    metric_stats = await self._sync_sdk_metrics(
                        db=db,
                        metrics_data=metrics_data,
                        organization_id=organization_id,
                        user_id=user_id,
                        project_id=project_id,
                        still_served=served_metrics,
                    )
                    logger.info(f"sync_sdk_metrics returned: {metric_stats}")
                    stats["metric_sync"] = metric_stats

                # No live validation call here: the backend closes idle SDK
                # sockets after WS_IDLE_TIMEOUT (300s), so the SDK reconnects and
                # re-registers on a loop. Invoking the agent from this path meant a
                # real, traced turn every 5 minutes per connected agent.

                # Check if any errors occurred during endpoint sync
                errors = stats.get("errors", [])
                if errors:
                    logger.error(f"Endpoint sync completed with errors: {errors}")
                    logger.info("=== END HANDLE REGISTER MESSAGE (WITH ERRORS) ===")
                    return _with_endpoint_ids(
                        {
                            "type": "registered",
                            "status": "error",
                            "sync_stats": stats,
                            "errors": errors,
                            "message": f"Endpoint sync failed for {len(errors)} function(s)",
                        },
                        endpoint_ids,
                    )

                logger.info("=== END HANDLE REGISTER MESSAGE ===")
                return _with_endpoint_ids(
                    {"type": "registered", "status": "success", "sync_stats": stats},
                    endpoint_ids,
                )
            else:
                logger.warning(
                    f"Skipping endpoint sync - db: {db is not None}, "
                    f"org_id: {organization_id}, user_id: {user_id}"
                )

            logger.info("=== END HANDLE REGISTER MESSAGE ===")
            return {"type": "registered", "status": "success"}

        except Exception as e:
            logger.error(f"Error handling registration: {e}", exc_info=True)
            return {"type": "registered", "status": "error", "error": str(e)}

    async def _sync_sdk_metrics(
        self,
        db: Session,
        metrics_data: List[Dict[str, Any]],
        organization_id: str,
        user_id: str,
        project_id: str,
        still_served: AbstractSet[str] = frozenset(),
    ) -> Dict[str, Any]:
        """
        Sync SDK metrics with registered metrics.

        Args:
            db: Database session
            metrics_data: List of metric metadata from SDK
            organization_id: Organization ID
            user_id: User ID
            project_id: The connector's project

        Returns:
            Stats dict with created, updated, marked_inactive counts
        """
        try:
            from rhesis.backend.app.services.connector.handlers.metric_sync import (
                sync_sdk_metrics,
            )

            stats = sync_sdk_metrics(
                db=db,
                metrics_data=metrics_data,
                organization_id=organization_id,
                user_id=user_id,
                project_id=project_id,
                still_served=still_served,
            )
            logger.info(f"Synced SDK metrics: {stats}")
            return stats
        except Exception as e:
            logger.error(f"Failed to sync SDK metrics: {e}", exc_info=True)
            return {"created": 0, "updated": 0, "marked_inactive": 0, "errors": [str(e)]}

    async def _sync_function_endpoints(
        self,
        db: Session,
        project_id: str,
        environment: str,
        functions_data: List[Dict[str, Any]],
        organization_id: str,
        user_id: str,
        still_served: AbstractSet[str] = frozenset(),
        sdk_version: Optional[str] = None,
    ) -> Dict[str, Any]:
        """
        Sync SDK function endpoints with registered functions.

        Args:
            db: Database session
            project_id: Project identifier
            environment: Environment name
            functions_data: List of function metadata
            organization_id: Organization ID
            user_id: User ID

        Returns:
            Stats dict with created, updated, marked_inactive counts
        """
        try:
            from rhesis.backend.app.services.endpoint import EndpointService

            endpoint_service = EndpointService()
            stats = await endpoint_service.sync_sdk_endpoints(
                db=db,
                project_id=project_id,
                environment=environment,
                functions_data=functions_data,
                organization_id=organization_id,
                user_id=user_id,
                still_served=still_served,
                sdk_version=sdk_version,
            )
            logger.info(f"Synced SDK endpoints for {project_id}:{environment}: {stats}")
            return stats
        except Exception as e:
            logger.error(f"Failed to sync function endpoints: {e}", exc_info=True)
            return {"created": 0, "updated": 0, "marked_inactive": 0, "errors": [str(e)]}


# Global registration handler instance
registration_handler = RegistrationHandler()
