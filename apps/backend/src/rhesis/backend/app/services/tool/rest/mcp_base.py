"""What the clients that read a provider's MCP server without a model share."""

import json
import logging
from contextlib import asynccontextmanager
from typing import Any, AsyncIterator, Dict, Optional, Self

from mcp.shared.exceptions import McpError

from rhesis.sdk.agents.mcp import MCPClient

logger = logging.getLogger(__name__)


class McpServiceClient:
    """Makes fixed calls on a provider's MCP server, so no model is involved.

    A provider says what to try for a connection test in ``_check``. It overrides
    ``_parse`` and ``_refusal`` where its answers are not plain JSON or need other words.
    """

    name: str
    #: The server for ``from_token``.
    url: str
    #: What to try when reconnecting does not help.
    access_hint = ""

    def __init__(self, client: MCPClient, scope: Dict[str, str] | None = None):
        self._client = client
        #: What the connection is limited to, such as a board.
        self._scope = scope or {}

    @classmethod
    def from_token(cls, access_token: str, url: str | None = None) -> Self:
        headers = {"Authorization": f"Bearer {access_token}"}
        return cls(MCPClient(cls.name, "http", {"url": url or cls.url, "headers": headers}))

    async def health_check(self, tool_metadata: Dict[str, Any] | None = None) -> Dict[str, Any]:
        """Verify the connection by reading something small."""
        try:
            async with self._connected():
                message = await self._check()
        except ValueError as e:
            return {"is_authenticated": "No", "message": str(e)}
        return {"is_authenticated": "Yes", "message": message}

    async def _check(self) -> str:
        """Read something and say what Rhesis is connected to, or raise a ``ValueError``."""
        raise NotImplementedError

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
        try:
            result = await self._client.call_tool(tool, arguments)
        except McpError as e:
            raise ValueError(f"{self.name} refused the request. {e}") from e
        text = "".join(getattr(block, "text", "") for block in result.content)
        try:
            if result.isError:
                raise self._refusal(text)
            return self._parse(text)
        except ValueError:
            logger.warning("%s refused %s: %s", self.name, tool, text[:300])
            raise

    def _parse(self, text: str) -> Dict[str, Any]:
        try:
            return json.loads(text)
        except json.JSONDecodeError as e:
            raise ValueError(f"Rhesis could not read {self.name}'s answer. Try again.") from e

    def _refusal(self, text: str) -> ValueError:
        """The error to raise for an answer that the server marked as one."""
        return ValueError(f"{self.name} refused the request. {text[:300]}")

    async def _create(self, tool: str, arguments: Dict[str, Any]) -> Dict[str, Any]:
        """Like ``_call``, for an issue: losing the answer does not mean it was not created."""
        try:
            return await self._call(tool, arguments)
        except ConnectionError as e:
            raise ValueError(
                f"{self.name} did not confirm the issue. Check there that it was not created, "
                "then try again."
            ) from e


def comment_markdown(author: Optional[Dict[str, Any]], body: Optional[str]) -> str:
    """A comment as Markdown. The author is missing for people who left."""
    return f"**{(author or {}).get('name') or 'Unknown'}:** {body or ''}"
