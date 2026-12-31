"""The tools the model may ask for, and how its requests are run.

The model only writes a request. This module decides whether to run it: only the tools offered
here, only a few at a time, and always as the signed-in person.
"""

from __future__ import annotations

from collections.abc import Sequence

from entrepataseturnos_agent.chat.dates import in_brazil_time
from entrepataseturnos_agent.chat.port import ChatStats, ReplySink
from entrepataseturnos_agent.llm.port import ToolCall, ToolResult, ToolSpec
from entrepataseturnos_agent.tools.registry import activity_for
from entrepataseturnos_agent.tools.toolbox import ToolAnswer, Toolbox
from entrepataseturnos_agent.web.auth import CallerIdentity

# Far fewer than the registry allows: only what the model needs, and nothing that changes data.
# The last three are for administrators. The sign-in token does not say who is one, so everybody's
# model sees them and the API, which knows, refuses them to customers (``not_allowed``).
OFFERED = frozenset(
    {
        "baths_availability",
        "stays_free_dates",
        "baths_list_mine",
        "stays_list_mine",
        "baths_list_all",
        "stays_list_all",
        "events_day",
    }
)
MAX_ROUNDS = 5  # times the model may ask for tools in one message
MAX_CALLS_PER_ROUND = 5


async def offered_tools(tools: Toolbox) -> tuple[ToolSpec, ...]:
    """Their names, descriptions and arguments, as the MCP server publishes them."""
    catalog = await tools.available()
    return tuple(tool for tool in catalog.tools if tool.name in OFFERED)


async def run_calls(
    calls: Sequence[ToolCall],
    tools: Toolbox,
    identity: CallerIdentity,
    sink: ReplySink,
    stats: ChatStats,
) -> tuple[ToolResult, ...]:
    """One result for each request, in order: the model needs an answer even to a refused one."""
    results = []
    for number, call in enumerate(calls):
        if call.name not in OFFERED:
            answer = ToolAnswer("This tool is not available in this chat.", is_error=True)
        elif number >= MAX_CALLS_PER_ROUND:
            answer = ToolAnswer("Too many calls at once: not run.", is_error=True)
        elif call.arguments is None:
            answer = ToolAnswer("The arguments must be a JSON object.", is_error=True)
        else:
            await sink.activity(*activity_for(call.name))
            stats.tool_calls += 1
            answer = await tools.call(call.name, call.arguments, identity)
        results.append(ToolResult(call.id, call.name, _as_data(answer.text), answer.is_error))
    return tuple(results)


def _as_data(text: str) -> str:
    """Marked as information, in Brasília time. ``<`` is escaped: no value can end the block."""
    return f"<data>{in_brazil_time(text).replace('<', '\\u003c')}</data>"
