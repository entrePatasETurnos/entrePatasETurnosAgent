"""The tools Patu may use right now, and Patu's instructions.

See contracts/mcp-client.md and data-model §5. Cached for 5 minutes. Effective tools = allowlist ∩
the server's ``tools/list`` ∩ read-only markers, with an object ``inputSchema``. A failed refresh
keeps the stale entry; with nothing ever fetched the built-in instructions are used and no tools
are offered.
"""

from __future__ import annotations

import json
import time
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from typing import Any

import anyio
import mcp_types as types
from jsonschema import Draft202012Validator
from jsonschema.exceptions import SchemaError

from entrepataseturnos_agent.chat.prompt import FALLBACK_INSTRUCTIONS
from entrepataseturnos_agent.llm.port import ToolSpec
from entrepataseturnos_agent.log import get_logger
from entrepataseturnos_agent.tools.client import McpClient, McpUnavailable

TTL_SECONDS = 300.0
RETRY_AFTER_FAILURE_SECONDS = 30.0
TRUNCATION_MARKER = "\n…[truncated]"
IMAGE_NOTE = "[image omitted: images are not shown in this chat]"
RESOURCE_NOTE = "[attachment omitted: not shown in this chat]"
MAX_VALIDATION_MESSAGE = 300


@dataclass(frozen=True)
class CatalogEntry:
    instructions: str
    tools: tuple[ToolSpec, ...]
    validators: Mapping[str, Draft202012Validator] = field(default_factory=dict, repr=False)
    fetched: bool = True

    @property
    def names(self) -> frozenset[str]:
        return frozenset(t.name for t in self.tools)


@dataclass(frozen=True)
class RenderedResult:
    text: str
    result_bytes: int
    truncated: bool


FALLBACK_ENTRY = CatalogEntry(instructions=FALLBACK_INSTRUCTIONS, tools=(), fetched=False)


def _is_read_only(tool: types.Tool) -> bool:
    notes = tool.annotations
    return notes is not None and notes.read_only_hint is True and notes.destructive_hint is not True


def _valid_schema(schema: Any) -> bool:
    if not isinstance(schema, dict) or schema.get("type") != "object":
        return False
    try:
        Draft202012Validator.check_schema(schema)
    except SchemaError:
        return False
    return True


def build_entry(
    instructions: str | None, listed: list[types.Tool], allowed: frozenset[str]
) -> tuple[CatalogEntry, dict[str, list[str]]]:
    """The effective catalog, plus the drift between the allowlist and the server (names only)."""
    by_name = {tool.name: tool for tool in listed}
    drift: dict[str, list[str]] = {"not_listed": [], "not_read_only": [], "bad_schema": []}
    specs: list[ToolSpec] = []
    validators: dict[str, Draft202012Validator] = {}
    for name in sorted(allowed):
        tool = by_name.get(name)
        if tool is None:
            drift["not_listed"].append(name)
        elif not _is_read_only(tool):
            drift["not_read_only"].append(name)
        elif not _valid_schema(tool.input_schema):
            drift["bad_schema"].append(name)
        else:
            schema = dict(tool.input_schema)
            specs.append(
                ToolSpec(name=name, description=tool.description or "", input_schema=schema)
            )
            validators[name] = Draft202012Validator(schema)
    entry = CatalogEntry(
        instructions=instructions or FALLBACK_INSTRUCTIONS,
        tools=tuple(specs),
        validators=validators,
    )
    return entry, {k: v for k, v in drift.items() if v}


def validate_arguments(entry: CatalogEntry, name: str, arguments: Mapping[str, Any]) -> str | None:
    """None when valid, else a short message for the model (never logged)."""
    validator = entry.validators.get(name)
    if validator is None:
        return "unknown tool"
    error = next(iter(validator.iter_errors(dict(arguments))), None)
    if error is None:
        return None
    where = "/".join(str(p) for p in error.absolute_path) or "arguments"
    return f"{where}: {error.message}"[:MAX_VALIDATION_MESSAGE]


def _cap(text: str, max_bytes: int) -> tuple[str, int, bool]:
    raw = text.encode("utf-8")
    if len(raw) <= max_bytes:
        return text, len(raw), False
    room = max(max_bytes - len(TRUNCATION_MARKER.encode("utf-8")), 0)
    return raw[:room].decode("utf-8", errors="ignore") + TRUNCATION_MARKER, len(raw), True


def render_result(result: types.CallToolResult, max_bytes: int) -> RenderedResult:
    """Text for the model: structured content as compact JSON, else text blocks; media dropped."""
    parts: list[str] = []
    if result.structured_content is not None:
        parts.append(
            json.dumps(result.structured_content, ensure_ascii=False, separators=(",", ":"))
        )
    for block in result.content:
        if isinstance(block, types.TextContent):
            if result.structured_content is None:
                parts.append(block.text)
        elif isinstance(block, types.ImageContent | types.AudioContent):
            parts.append(IMAGE_NOTE)
        else:
            parts.append(RESOURCE_NOTE)
    text, size, truncated = _cap("\n".join(parts), max_bytes)
    return RenderedResult(text=text, result_bytes=size, truncated=truncated)


class ToolCatalog:
    def __init__(
        self,
        client: McpClient,
        *,
        ttl: float = TTL_SECONDS,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self._client = client
        self._ttl = ttl
        self._clock = clock
        self._entry: CatalogEntry | None = None
        self._fresh_until = 0.0
        self._lock = anyio.Lock()

    async def get(self, timeout: float) -> CatalogEntry:
        if self._clock() < self._fresh_until:
            return self._entry or FALLBACK_ENTRY
        async with self._lock:
            if self._clock() < self._fresh_until:
                return self._entry or FALLBACK_ENTRY
            log = get_logger()
            try:
                async with self._client.session(timeout=timeout) as session:
                    with anyio.fail_after(timeout):
                        listed = await session.list_tools()
                    instructions = session.instructions
            except (McpUnavailable, TimeoutError) as exc:
                log.warning(
                    "tools.catalog_refresh_failed", extra={"error_type": type(exc).__name__}
                )
                self._fresh_until = self._clock() + RETRY_AFTER_FAILURE_SECONDS
                return self._entry or FALLBACK_ENTRY
            entry, drift = build_entry(instructions, listed, self._client.server.allowed_tools)
            if drift:
                log.warning("tools.catalog_drift", extra=drift)
            self._entry = entry
            self._fresh_until = self._clock() + self._ttl
            return entry
