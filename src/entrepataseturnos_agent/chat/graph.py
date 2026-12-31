import time
from dataclasses import dataclass
from typing import Annotated, Literal, NotRequired, TypedDict

from langgraph.channels import UntrackedValue
from langgraph.checkpoint.base import BaseCheckpointSaver
from langgraph.graph import END, START, StateGraph
from langgraph.graph.state import CompiledStateGraph
from langgraph.runtime import Runtime

from entrepataseturnos_agent.chat.dates import brazil_today
from entrepataseturnos_agent.chat.dogs import Dog, parse_dogs, select_dog
from entrepataseturnos_agent.chat.model_tools import MAX_ROUNDS, offered_tools, run_calls
from entrepataseturnos_agent.chat.port import ChatStats, Finish, ReplySink
from entrepataseturnos_agent.chat.prices import ServicePrices, prices_for
from entrepataseturnos_agent.chat.prompt import SYSTEM_PROMPT, user_message
from entrepataseturnos_agent.llm import port as llm_port
from entrepataseturnos_agent.log import get_logger
from entrepataseturnos_agent.tools.client import McpUnavailable
from entrepataseturnos_agent.tools.toolbox import Toolbox
from entrepataseturnos_agent.web.auth import CallerIdentity
from entrepataseturnos_agent.web.schemas import Turn

MODEL_TIMEOUT_SECONDS = 60.0
MAX_OUTPUT_TOKENS = 1024


@dataclass
class Context:
    """Given to every node for one message. Not part of the state: never saved, never shown to
    the model."""

    tools: Toolbox
    identity: CallerIdentity
    llm: llm_port.LLMProvider
    stats: ChatStats
    sink: ReplySink


class State(TypedDict):
    """With a session, the state is saved between messages, except the ``UntrackedValue`` keys:
    those are sent or loaded again for every message."""

    graph_state: str
    history: Annotated[tuple[Turn, ...], UntrackedValue]
    # NotRequired: the graph starts without it; find_my_user fills it in.
    profile: NotRequired[Annotated[str, UntrackedValue]]
    # list_dogs fills in dogs; choose_dog fills in dog (None: not known, which is fine
    # for a general question; the model asks when it needs to know).
    dogs: NotRequired[Annotated[list[Dog], UntrackedValue]]
    dog: NotRequired[Dog | None]
    # list_prices fills it in, for that dog if there is one (None: the list is unavailable).
    prices: NotRequired[Annotated[list[ServicePrices] | None, UntrackedValue]]
    # The loop: turn is the model's last answer (text, or requests for tools); rounds are the
    # requests already run, with their results.
    turn: NotRequired[Annotated[llm_port.ModelTurn, UntrackedValue]]
    rounds: NotRequired[Annotated[list[llm_port.ToolRound], UntrackedValue]]
    finish: NotRequired[Annotated[Finish, UntrackedValue]]


async def find_my_user(state: State, runtime: Runtime[Context]) -> dict[str, str]:
    tools, me = runtime.context.tools, runtime.context.identity
    profile = await tools.call("profile_me", {}, me)
    return {"profile": profile.text}


async def list_dogs(state: State, runtime: Runtime[Context]) -> dict[str, list[Dog]]:
    tools, me = runtime.context.tools, runtime.context.identity
    answer = await tools.call("pets_list_all", {}, me)
    # A failure must not look like "you have no dogs": the chat reports it as unavailable.
    if answer.is_error:
        raise McpUnavailable("pets_list_all failed")
    try:
        return {"dogs": parse_dogs(answer.text)}
    except (ValueError, KeyError, TypeError):
        raise McpUnavailable("pets_list_all returned an unexpected result") from None


def choose_dog(state: State) -> dict[str, Dog | None]:
    dogs, history, message = state["dogs"], state["history"], state["graph_state"]
    if "dog" not in state:  # no session, or its memory is gone: work it out from the history
        return {"dog": select_dog(dogs, history, message)}
    saved = state["dog"]
    # Only a dog the person still has. The last turn is the question a number may answer.
    current = next((dog for dog in dogs if saved and dog["id"] == saved["id"]), None)
    return {"dog": select_dog(dogs, history[-1:], message, current)}


async def list_prices(
    state: State, runtime: Runtime[Context]
) -> dict[str, list[ServicePrices] | None]:
    """The retrieval step: today's prices, only those that fit the dog, if one is chosen."""
    tools, me = runtime.context.tools, runtime.context.identity
    result = await tools.call("services_list", {}, me)
    # Unlike the dogs, prices are not needed for every message: without them the chat goes on, and
    # the model is told they are unavailable.
    if result.is_error:
        return {"prices": None}
    try:
        return {"prices": prices_for(result.text, state["dog"])}
    except (ValueError, KeyError, TypeError):
        get_logger().warning("chat.price_list_unexpected")
        return {"prices": None}


async def answer(state: State, runtime: Runtime[Context]) -> dict[str, str | llm_port.ModelTurn]:
    """The model writes the reply, or asks for tools: then run_tools runs them and we come back."""
    llm, stats = runtime.context.llm, runtime.context.stats
    conversation: list[llm_port.ExchangeItem] = [
        llm_port.Turn(turn.role, turn.text) for turn in state["history"]
    ]
    question = user_message(
        state["dog"], state["dogs"], state["prices"], state["graph_state"], brazil_today()
    )
    conversation.append(llm_port.Turn("user", question))
    conversation += state.get("rounds", [])
    offered = await offered_tools(runtime.context.tools)

    stats.model_calls += 1
    started, outcome, usage = time.monotonic(), "error", llm_port.Usage()
    try:
        turn = await llm.complete(
            SYSTEM_PROMPT,
            conversation,
            tools=offered,
            max_output_tokens=MAX_OUTPUT_TOKENS,
            timeout=MODEL_TIMEOUT_SECONDS,
        )
        outcome, usage = turn.stop, turn.usage
    finally:
        # Counters only: never the prompt or the reply.
        get_logger().info(
            "audit.model_call",
            extra={
                "provider": llm.name,
                "model": llm.model,
                "outcome": outcome,
                "latency_ms": int((time.monotonic() - started) * 1000),
                "input_tokens": usage.input_tokens,
                "output_tokens": usage.output_tokens,
            },
        )
    if turn.tool_calls:
        return {"turn": turn}
    if not turn.text:
        raise llm_port.ProviderRequestError(llm.name)
    return {"turn": turn, "graph_state": turn.text}


def next_step(state: State) -> Literal["run_tools", "give_up", "__end__"]:
    if not state["turn"].tool_calls:
        return "__end__"
    return "run_tools" if len(state.get("rounds", [])) < MAX_ROUNDS else "give_up"


async def run_tools(state: State, runtime: Runtime[Context]) -> dict[str, list[llm_port.ToolRound]]:
    """Runs what the model asked for. The code decides: see model_tools."""
    context, turn = runtime.context, state["turn"]
    results = await run_calls(
        turn.tool_calls, context.tools, context.identity, context.sink, context.stats
    )
    return {"rounds": [*state.get("rounds", []), llm_port.ToolRound(turn, results)]}


def give_up(state: State) -> dict[str, str]:
    return {
        "graph_state": "Não consegui terminar essa consulta. Pode reformular a pergunta ou "
        "consultar o site da Entre Patas e Turnos.",
        "finish": "limit",
    }


def build_graph(
    checkpointer: BaseCheckpointSaver[str] | None = None,
) -> CompiledStateGraph[State, Context, State, State]:
    builder = StateGraph(State, context_schema=Context)

    builder.add_node("find_my_user", find_my_user)
    builder.add_node("list_dogs", list_dogs)
    builder.add_node("choose_dog", choose_dog)
    builder.add_node("list_prices", list_prices)
    builder.add_node("answer", answer)
    builder.add_node("run_tools", run_tools)
    builder.add_node("give_up", give_up)

    builder.add_edge(START, "find_my_user")
    builder.add_edge("find_my_user", "list_dogs")
    builder.add_edge("list_dogs", "choose_dog")
    builder.add_edge("choose_dog", "list_prices")
    builder.add_edge("list_prices", "answer")
    builder.add_conditional_edges("answer", next_step)
    builder.add_edge("run_tools", "answer")  # back to the model: this edge is the loop
    builder.add_edge("give_up", END)

    return builder.compile(checkpointer=checkpointer)
