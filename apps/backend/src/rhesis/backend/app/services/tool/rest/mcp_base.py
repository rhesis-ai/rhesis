"""What the clients for approved connections share: a session on the provider's MCP server."""

import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict

from rhesis.sdk.agents.mcp import MCPClient

logger = logging.getLogger(__name__)


class McpServiceClient:
    """Makes fixed calls on a provider's MCP server, so no model is involved."""

    name: str
    #: What to try when reconnecting does not help.
    access_hint = ""

    def __init__(self, client: MCPClient, scope: Dict[str, str] | None = None):
        self._client = client
        #: What the connection is limited to, such as a board.
        self._scope = scope or {}

    @asynccontextmanager
    async def _connected(self) -> AsyncIterator[None]:
        try:
            await self._client.connect()
            yield
        except ConnectionError as e:
            logger.warning("Could not connect to %s: %s", self.name, e)
            raise ValueError(
                f"{self.name} no longer accepts this connection. Reconnect it on the Tools page."
                f"{self.access_hint}"
                if str(e).startswith(("401", "403"))
                else f"Could not reach {self.name}. Try again."
            ) from e
        finally:
            await self._client.disconnect()

    async def _call(self, tool: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Call a tool and return its answer, or raise a ``ValueError`` people can read."""
        raise NotImplementedError

    async def _create(self, tool: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Like ``_call``, for an issue: losing the answer does not mean it was not created."""
        try:
            return await self._call(tool, arguments)
        except ConnectionError as e:
            raise ValueError(
                f"{self.name} did not confirm the issue. Check there that it was not created, "
                "then try again."
            ) from e
