"""Spec 004 research R3: one engine for both transports; a sink receives deltas and activity."""

from __future__ import annotations

import io
from collections.abc import Sequence
from pathlib import Path

import anyio
import pytest

from entrepataseturnos_agent.chat.service import APOLOGY, ChatLimitsConfig, ChatService, ChatStats
from entrepataseturnos_agent.llm.port import (
    ExchangeItem,
    ModelTurn,
    ProviderUnavailableError,
    ToolCall,
    ToolSpec,
)
from entrepataseturnos_agent.tools.catalog import ToolCatalog
from entrepataseturnos_agent.tools.client import McpClient, build_http_client
from entrepataseturnos_agent.tools.registry import ENTREPATAS_MCP
from entrepataseturnos_agent.web.schemas import ChatRequest
from tests.contract.mcp_stub import StubMcp
from tests.fakes import FakeModel, text, tool, tool_rounds
from tests.support import MODEL, caller
from tests.web.conftest import DEFAULT_LIMITS, events

pytestmark = pytest.mark.anyio

FREE_DATES = {"start": "2027-01-01", "end": "2027-01-31"}


class Sink:
    def __init__(self) -> None:
        self.items: list[tuple[str, str]] = []

    async def delta(self, text: str) -> None:
        self.items.append(("delta", text))

    async def activity(self, kind: str, label: str) -> None:
        self.items.append(("activity", kind))

    @property
    def text(self) -> str:
        return "".join(v for k, v in self.items if k == "delta")

    @property
    def activities(self) -> list[str]:
        return [v for k, v in self.items if k == "activity"]


def service(stub: StubMcp, model: FakeModel, tmp_path: Path, **limits: float) -> ChatService:
    token_file = tmp_path / "mcp-token"
    token_file.write_text("service-token")
    mcp = McpClient(stub.url, ENTREPATAS_MCP, build_http_client(token_file))
    cfg = ChatLimitsConfig(**{**DEFAULT_LIMITS, **limits})  # type: ignore[arg-type]
    return ChatService(model, MODEL, mcp, ToolCatalog(mcp), cfg)


def preface_then_tool_then_answer(
    system: str, exchange: Sequence[ExchangeItem], tools: Sequence[ToolSpec]
) -> ModelTurn:
    if not tool_rounds(exchange):
        return ModelTurn(
            text="Vou verificar.",
            tool_calls=(ToolCall("c1", "stays_free_dates", FREE_DATES),),
            stop="tool_use",
        )
    return text("Temos vagas em 05/01/2027.")


async def test_deltas_carry_the_whole_answer_including_text_before_tools(
    mcp_stub: StubMcp, tmp_path: Path
) -> None:
    model = FakeModel(respond=preface_then_tool_then_answer, delta_size=3)
    sink = Sink()
    outcome = await service(mcp_stub, model, tmp_path).answer(
        ChatRequest(message="Tem vaga?"), caller(), ChatStats(), sink=sink
    )
    assert outcome.finish == "complete"
    assert sink.text == outcome.text == "Vou verificar.\n\nTemos vagas em 05/01/2027."
    assert model.streamed == 2
    # The activity comes after the preface and before the answer.
    kinds = [k for k, _ in sink.items]
    first_activity = kinds.index("activity")
    assert "delta" in kinds[:first_activity] and "delta" in kinds[first_activity:]
    assert sink.activities == ["availability"]


async def test_activity_only_for_executed_tool_calls(mcp_stub: StubMcp, tmp_path: Path) -> None:
    calls = (
        ToolCall("c1", "stays_cancel", {"id": 1}),  # not allowlisted
        ToolCall("c2", "stays_free_dates", {"start": 1}),  # fails the schema
        ToolCall("c3", "profile_me", {}),  # runs
        ToolCall("c4", "pets_get", {"id": 1}),  # over the budget of 1
    )
    model = FakeModel(
        script=[ModelTurn(text=None, tool_calls=calls, stop="tool_use"), text("Pronto.")]
    )
    sink = Sink()
    await service(mcp_stub, model, tmp_path, max_tool_calls=3).answer(
        ChatRequest(message="oi"), caller(), ChatStats(), sink=sink
    )
    assert sink.activities == ["account"]
    assert [c.name for c in mcp_stub.calls] == ["profile_me"]


async def test_limit_answer_and_apology_arrive_as_deltas(mcp_stub: StubMcp, tmp_path: Path) -> None:
    model = FakeModel(
        script=[tool("profile_me"), ProviderUnavailableError("openai", 1)],
    )
    sink = Sink()
    outcome = await service(mcp_stub, model, tmp_path, max_tool_calls=1).answer(
        ChatRequest(message="oi"), caller(), ChatStats(), sink=sink
    )
    assert outcome.finish == "limit"
    assert sink.text == outcome.text == APOLOGY


async def test_empty_final_turn_sends_the_apology(mcp_stub: StubMcp, tmp_path: Path) -> None:
    sink = Sink()
    outcome = await service(mcp_stub, FakeModel(script=[text("")]), tmp_path).answer(
        ChatRequest(message="oi"), caller(), ChatStats(), sink=sink
    )
    assert outcome.finish == "limit"
    assert sink.text == outcome.text == APOLOGY


async def test_without_sink_complete_is_used(mcp_stub: StubMcp, tmp_path: Path) -> None:
    model = FakeModel(respond=preface_then_tool_then_answer)
    outcome = await service(mcp_stub, model, tmp_path).answer(ChatRequest(message="oi"), caller())
    assert model.streamed == 0
    assert outcome.text == "Temos vagas em 05/01/2027."  # 0.3.0: the last turn's text


async def test_cancelled_tool_call_is_audited_as_cancelled(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    mcp_stub.tool_delay = 2.0
    model = FakeModel(respond=preface_then_tool_then_answer)
    chat = service(mcp_stub, model, tmp_path)
    with anyio.move_on_after(0.5):
        await chat.answer(ChatRequest(message="oi"), caller(), ChatStats(), sink=Sink())
    tools = events(logs, "audit.tool_call")
    assert [t["outcome"] for t in tools] == ["cancelled"]


async def test_cancelled_model_call_is_audited_as_cancelled(
    mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO
) -> None:
    model = FakeModel(respond=lambda *_: text("x" * 400), delta_size=1, delta_delay=0.05)
    chat = service(mcp_stub, model, tmp_path)
    with anyio.move_on_after(0.3):
        await chat.answer(ChatRequest(message="oi"), caller(), ChatStats(), sink=Sink())
    assert [m["outcome"] for m in events(logs, "audit.model_call")] == ["cancelled"]
