"""Turn a Rhesis task into an issue in a connected tool."""

import json
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, NamedTuple, Optional, Protocol

import anyio
from sqlalchemy.orm import Session

from rhesis.backend.app import schemas
from rhesis.backend.app.crud import task as task_crud
from rhesis.backend.app.crud import tool as tool_crud
from rhesis.backend.app.database import advisory_xact_lock
from rhesis.backend.app.services.tool.actions import resolve_provider, route
from rhesis.backend.app.services.tool.oauth import renew_if_needed
from rhesis.backend.app.services.tool.providers import get_manifest
from rhesis.backend.app.services.tool.providers.spec import ToolAction, Transport
from rhesis.backend.app.services.tool.rest.config import get_rest_client
from rhesis.backend.app.services.tool.rest.linear_mcp import LinearMcpClient
from rhesis.backend.app.services.tool.rest.schemas import IssueDestination

#: Where a task keeps its issue.
ISSUE_KEY = "issue"
#: The same for issues made through the older Jira-only route.
JIRA_ISSUE_KEY = "jira_issue"


class IssueClient(Protocol):
    """What a provider needs to take issues."""

    #: What the provider calls the place an issue is created in.
    destination_label: str

    def configured_destination(self, tool_metadata: Dict[str, Any]) -> Optional[IssueDestination]:
        """The one place the connection is limited to, or None if the person chooses."""

    async def list_destinations(self) -> List[IssueDestination]:
        """The places to choose from. Not called when one is configured."""

    async def create_issue(
        self, destination: str, title: str, description: str, link: str
    ) -> Dict[str, Any]:
        """Create the issue and return its ``issue_key`` and ``issue_url``."""


class _Connection(NamedTuple):
    provider: str
    client: IssueClient
    configured: Optional[IssueDestination]
    needs_write_approval: bool


def _connection(db: Session, tool_id: str, organization_id: str, user_id: str) -> _Connection:
    """The issue client of a saved tool. Runs in a worker thread."""
    provider = resolve_provider(db, organization_id, tool_id=tool_id, user_id=user_id)
    transport = route(provider, ToolAction.CREATE_TICKET)
    tool = tool_crud.get_tool(db, uuid.UUID(tool_id), organization_id, user_id)
    needs_write_approval, metadata = tool.needs_write_approval, tool.tool_metadata or {}
    if transport is Transport.REST:
        client = get_rest_client(db, tool_id, organization_id, user_id)
    else:
        renew_if_needed(db, tool)
        auth = get_manifest(provider).oauth
        token = json.loads(tool.credentials)[auth.credential_key]
        client = LinearMcpClient.from_token(
            token, auth.resource_for(write=not needs_write_approval)
        )
    return _Connection(
        provider, client, client.configured_destination(metadata), needs_write_approval
    )


async def list_issue_destinations(
    db: Session, tool_id: str, organization_id: str, user_id: str
) -> Dict[str, Any]:
    """Where issues can be created with this connection."""
    connection = await anyio.to_thread.run_sync(_connection, db, tool_id, organization_id, user_id)
    client = connection.client
    return {
        "label": client.destination_label,
        "destinations": (
            [connection.configured] if connection.configured else await client.list_destinations()
        ),
    }


class _Draft(NamedTuple):
    connection: _Connection
    title: str
    description: str


def _draft(
    db: Session, task_id: uuid.UUID, tool_id: str, organization_id: str, user_id: str
) -> _Draft:
    """Read the task and its connection. Runs in a worker thread."""
    connection = _connection(db, tool_id, organization_id, user_id)
    if connection.needs_write_approval:
        name = get_manifest(connection.provider).display_name
        raise ValueError(f"Approve write access to {name} first.")

    # Held until the issue is saved, so a second request waits here and then sees it.
    # After the connection, whose renewal commits and would let go of the lock.
    advisory_xact_lock(db, f"task-issue:{task_id}")
    task = task_crud.get_task(db, task_id, organization_id, user_id)
    if not task:
        raise ValueError(f"Task '{task_id}' not found")
    metadata = task.task_metadata or {}
    if metadata.get(ISSUE_KEY) or metadata.get(JIRA_ISSUE_KEY):
        raise ValueError("This task already has an issue. Reload the page to see it.")
    return _Draft(connection, task.title, task.description or "")


def _record(
    db: Session,
    task_id: uuid.UUID,
    metadata_key: str,
    issue: Dict[str, Any],
    organization_id: str,
    user_id: str,
) -> None:
    """Write the created issue back onto the task. Runs in a worker thread."""
    task = task_crud.get_task(db, task_id, organization_id, user_id)
    # A new dict: SQLAlchemy misses in-place edits to a JSON dict.
    metadata = {
        **(task.task_metadata or {}),
        metadata_key: {**issue, "created_at": datetime.now(timezone.utc).isoformat()},
    }
    task_crud.update_task(
        db=db,
        task_id=task_id,
        task=schemas.TaskUpdate(task_metadata=metadata),
        organization_id=organization_id,
        user_id=user_id,
    )


async def create_issue_from_task(
    db: Session,
    task_id: uuid.UUID,
    tool_id: str,
    organization_id: str,
    user_id: str,
    *,
    link: str,
    destination_id: Optional[str] = None,
    metadata_key: str = ISSUE_KEY,
) -> Dict[str, Any]:
    """Create an issue from a task and link the two.

    Database work runs in worker threads, so only the call to the provider is on
    the event loop.

    Raises:
        ToolConfigurationError: If the tool is missing or cannot take issues.
        ValueError: If the request is incomplete or the provider refuses.
    """
    connection, title, description = await anyio.to_thread.run_sync(
        _draft, db, task_id, tool_id, organization_id, user_id
    )
    if metadata_key == JIRA_ISSUE_KEY and connection.provider != "jira":
        raise ValueError(f"Tool '{tool_id}' is not a Jira integration")
    # The connection's own limit wins over what the request asks for.
    destination = connection.configured.id if connection.configured else destination_id
    if not destination:
        raise ValueError(f"Choose a {connection.client.destination_label.lower()} for the issue.")

    created = await connection.client.create_issue(destination, title, description, link)
    issue = {**created, "tool_id": tool_id, "provider": connection.provider}
    await anyio.to_thread.run_sync(
        _record, db, task_id, metadata_key, issue, organization_id, user_id
    )
    return created
