"""The MCP servers the agent may use, and which of their tools.

Kept in version control (constitution III).

This version offers only read-only tools (spec 003 Clarifications; TODO-2 adds write tools with
confirmation). Changing this list requires a security review.
"""

from __future__ import annotations

from collections.abc import Mapping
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
            "services_list",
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

# --- spec 004: what the person sees while a tool runs (research R8) -----------------------------
# Only a coarse kind and a fixed pt-BR label reach the client: never tool names, arguments or
# results. Every allowlisted tool must be mapped (tests/unit/test_activity_kinds.py).

ActivityKind = Literal["availability", "bookings", "pets", "account", "schedule", "info", "lookup"]

ACTIVITY_LABELS: Mapping[ActivityKind, str] = {
    "availability": "Consultando disponibilidade…",
    "bookings": "Consultando suas reservas…",
    "pets": "Consultando os pets…",
    "account": "Consultando sua conta…",
    "schedule": "Consultando a agenda do dia…",
    "info": "Consultando informações do hotel…",
    "lookup": "Consultando informações…",
}

ACTIVITY_KINDS: Mapping[str, ActivityKind] = {
    "info_get": "info",
    "profile_me": "account",
    "services_list": "info",
    "pets_list": "pets",
    "pets_list_all": "pets",
    "pets_get": "pets",
    "pets_search": "pets",
    "stays_get": "bookings",
    "stays_list_mine": "bookings",
    "stays_list_all": "schedule",
    "stays_availability": "availability",
    "stays_free_dates": "availability",
    "stays_check_in_times": "availability",
    "stays_check_out_times": "availability",
    "baths_get": "bookings",
    "baths_list_mine": "bookings",
    "baths_list_all": "schedule",
    "baths_availability": "availability",
    "events_day": "schedule",
    "accounts_list": "account",
    "accounts_get": "account",
    "accounts_registration_get": "account",
    "roles_change_get": "account",
}


def activity_for(tool_name: str) -> tuple[ActivityKind, str]:
    kind = ACTIVITY_KINDS.get(tool_name, "lookup")
    return kind, ACTIVITY_LABELS[kind]
