"""What the core uses to reach the MCP server: list the tools, call a tool.

The safety rules live here, so no agent loop can skip them: only tools in the catalog (the
read-only allowlist of ``registry.py``) run, always as the signed-in person, and their token goes
to the MCP server without passing through the core.
"""

from __future__ import annotations

import re
import time
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import anyio
from mcp.shared.exceptions import MCPError

from entrepataseturnos_agent.log import get_logger
from entrepataseturnos_agent.tools.catalog import (
    CatalogEntry,
    ToolCatalog,
    render_result,
    validate_arguments,
)
from entrepataseturnos_agent.tools.client import (
    McpClient,
    McpTimeout,
    McpUnauthorized,
    McpUnavailable,
)
from entrepataseturnos_agent.web.auth import CallerIdentity

_TOOL_NAME = re.compile(r"[A-Za-z0-9_\-]{1,64}")


@dataclass(frozen=True)
class ToolAnswer:
    """Text to hand back to the model. Errors are answers too: the model can react to them."""

    text: str
    is_error: bool = False


class Toolbox:
    def __init__(
        self,
        client: McpClient,
        catalog: ToolCatalog,
        *,
        timeout_seconds: float,
        result_max_bytes: int,
    ) -> None:
        self._client = client
        self._catalog = catalog
        self._timeout = timeout_seconds
        self._max_bytes = result_max_bytes

    async def available(self) -> CatalogEntry:
        """The tools on offer (cached for 5 minutes). Never raises: ``fetched=False`` if down."""
        return await self._catalog.get(self._timeout)

    async def call(
        self, name: str, arguments: Mapping[str, Any], identity: CallerIdentity
    ) -> ToolAnswer:
        """Run one tool as ``identity``. Raises ``McpUnavailable`` if the server is down."""
        started = time.monotonic()
        outcome = "error"
        try:
            entry = await self.available()
            if name not in entry.names:
                outcome = "refused"
                return ToolAnswer("This tool is not available in this chat.", is_error=True)
            problem = validate_arguments(entry, name, arguments)
            if problem is not None:
                outcome = "invalid_arguments"
                return ToolAnswer(f"Invalid arguments: {problem}", is_error=True)
            try:
                async with self._client.session(self._timeout) as session:
                    result = await self._client.call_tool(
                        session, name, arguments, identity, self._timeout
                    )
            except McpTimeout:
                outcome = "timeout"
                raise
            except McpUnauthorized:
                outcome = "unauthorized"
                raise
            except McpUnavailable:
                outcome = "unavailable"
                raise
            except MCPError as exc:
                outcome = "tool_error"
                return ToolAnswer(f"The tool failed: {exc.message}"[:300], is_error=True)
            outcome = "tool_error" if result.is_error else "ok"
            return ToolAnswer(render_result(result, self._max_bytes).text, bool(result.is_error))
        except anyio.get_cancelled_exc_class():
            outcome = "cancelled"
            raise
        finally:
            get_logger().info(
                "audit.tool_call",
                extra={
                    # Names may come from a model: log them only when they look like one.
                    "tool": name if _TOOL_NAME.fullmatch(name) else "(invalid)",
                    "outcome": outcome,
                    "latency_ms": int((time.monotonic() - started) * 1000),
                },
            )
