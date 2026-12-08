"""The MCP servers the agent may use, and which of their tools.

Kept in version control (constitution III).

This version offers only read-only tools (spec 003 Clarifications; TODO-2 adds write tools with
confirmation). Changing this list requires a security review.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

CREDENTIAL_META_KEY = "br.com.entrepataseturnos/api-token"  # noqa: S105  # nosec B105 - a key name


@dataclass(frozen=True)
class McpServerConfig:
    name: str
    trust: Literal["first-party"]
    transport: Literal["streamable-http"]
    credential_meta_key: str
    allowed_tools: frozenset[str]


ENTREPATAS_MCP = McpServerConfig(
    name="entrepataseturnos-mcp",
    trust="first-party",
    transport="streamable-http",
    credential_meta_key=CREDENTIAL_META_KEY,
    allowed_tools=frozenset(
        {
            "info_get",
            "profile_me",
            "pets_list",
            "pets_list_all",
            "pets_get",
            "pets_search",
            "stays_get",
            "stays_list_mine",
            "stays_list_all",
            "stays_availability",
            "stays_free_dates",
            "stays_check_in_times",
            "stays_check_out_times",
            "baths_get",
            "baths_list_mine",
            "baths_list_all",
            "baths_availability",
            "events_day",
            "accounts_list",
            "accounts_get",
            "accounts_registration_get",
            "roles_change_get",
        }
    ),
)
