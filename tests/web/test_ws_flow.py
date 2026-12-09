"""Spec 004 User Story 1: a signed-in person chats with Patu over one live connection (T026)."""

from __future__ import annotations

import io
import threading
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient

from entrepataseturnos_agent.llm.port import ExchangeItem, ModelTurn, ToolCall, ToolSpec, Turn
from tests.contract.mcp_stub import StubMcp
from tests.fakes import FakeModel, last_user_text, text, tool_rounds
from tests.support import sign
from tests.web.conftest import events
from tests.web.ws_support import (
    answer_text,
    auth,
    chat,
    collect_reply,
    connect,
    make_ws_harness,
    recv,
)

FREE_DATES = {"start": "2027-01-01", "end": "2027-01-31"}
ANSWER = "Em janeiro há vagas de 6 a 12 e de 20 a 27."


def availability(
    system: str, exchange: Sequence[ExchangeItem], tools: Sequence[ToolSpec]
) -> ModelTurn:
    if not tool_rounds(exchange):
        return ModelTurn(
            text="Vou verificar.",
            tool_calls=(ToolCall("c1", "stays_free_dates", FREE_DATES),),
            stop="tool_use",
        )
    return text(ANSWER)


def test_reply_events_in_order(mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO) -> None:
    model = FakeModel(respond=availability, delta_size=5)
    harness = make_ws_harness(mcp_stub, model, tmp_path)
    token = sign(sub="42")
    with TestClient(harness.app) as client, connect(client) as ws:
        auth(ws, token)
        chat(ws, "m1", "Quais datas estão livres para hospedagem em janeiro?")
        reply = collect_reply(ws, "m1")

    kinds = [e["type"] for e in reply]
    assert kinds[0] == "ack" and kinds[-1] == "done"
    assert set(kinds[1:-1]) <= {"activity", "delta"}
    assert kinds.count("activity") == 1
    # The text before the tool call is part of the answer (research R3).
    assert answer_text(reply) == "Vou verificar.\n\n" + ANSWER
    activity = next(e for e in reply if e["type"] == "activity")
    assert activity == {
        "type": "activity",
        "id": "m1",
        "kind": "availability",
        "label": "Consultando disponibilidade…",
    }
    assert "stays_free_dates" not in str(reply) and "2027-01-01" not in str(reply)
    ack, done = reply[0], reply[-1]
    assert done["finish"] == "complete"
    cid = ack["correlation_id"]
    assert done["correlation_id"] == cid and len(cid) == 32

    # The tool ran as the person, under this message's correlation ID.
    assert [(c.name, c.meta_token, c.correlation_id) for c in mcp_stub.calls] == [
        ("stays_free_dates", token, cid)
    ]
    for record in events(logs, "audit.model_call") + events(logs, "audit.tool_call"):
        assert record["correlation_id"] == cid
    completed = events(logs, "chat.completed")
    assert len(completed) == 1
    assert completed[0]["transport"] == "ws" and completed[0]["correlation_id"] == cid
    assert completed[0]["connection_id"] == events(logs, "ws.opened")[0]["connection_id"]
    assert (completed[0]["model_calls"], completed[0]["tool_calls"]) == (2, 1)


def test_ack_comes_before_the_model_is_called(mcp_stub: StubMcp, tmp_path: Path) -> None:
    gate = threading.Event()

    async def wait_for_gate(*_: Any) -> ModelTurn:
        import anyio

        while not gate.is_set():
            await anyio.sleep(0.01)
        return text("oi")

    model = FakeModel(respond=wait_for_gate)
    harness = make_ws_harness(mcp_stub, model, tmp_path)
    with TestClient(harness.app) as client, connect(client) as ws:
        auth(ws)
        chat(ws, "m1", "oi")
        ack = recv(ws, timeout=1.0)
        assert ack["type"] == "ack"
        gate.set()
        assert collect_reply(ws, "m1")[-1]["type"] == "done"


def test_follow_up_on_the_same_connection(mcp_stub: StubMcp, tmp_path: Path) -> None:
    def echo(system: str, exchange: Sequence[ExchangeItem], tools: Sequence[ToolSpec]) -> ModelTurn:
        return text(f"turns={len(exchange)} last={last_user_text(exchange)}")

    model = FakeModel(respond=echo)
    harness = make_ws_harness(mcp_stub, model, tmp_path)
    with TestClient(harness.app) as client, connect(client) as ws:
        auth(ws)
        chat(ws, "m1", "janeiro?")
        first = collect_reply(ws, "m1")
        history = [
            {"role": "user", "text": "janeiro?"},
            {"role": "assistant", "text": answer_text(first)},
        ]
        chat(ws, "m2", "e em fevereiro?", history)
        second = collect_reply(ws, "m2")
    assert answer_text(second) == "turns=3 last=e em fevereiro?"
    assert model.calls[1].exchange[:2] == [
        Turn("user", "janeiro?"),
        Turn("assistant", answer_text(first)),
    ]
    assert first[0]["correlation_id"] != second[0]["correlation_id"]


def test_not_allowed_is_told_and_the_connection_stays(mcp_stub: StubMcp, tmp_path: Path) -> None:
    def forbidden(_args: dict[str, Any]) -> Any:
        return {"error": "forbidden", "message": "Você não tem permissão."}

    mcp_stub.results["stays_free_dates"] = forbidden
    model = FakeModel(respond=availability)
    harness = make_ws_harness(mcp_stub, model, tmp_path)
    with TestClient(harness.app) as client, connect(client) as ws:
        auth(ws)
        chat(ws, "m1", "Tem vaga?")
        assert collect_reply(ws, "m1")[-1]["type"] == "done"
        chat(ws, "m2", "Tem vaga?")
        assert collect_reply(ws, "m2")[-1]["type"] == "done"


def test_two_people_at_once_each_use_their_own_token(mcp_stub: StubMcp, tmp_path: Path) -> None:
    mcp_stub.tool_delay = 0.2  # both tool calls overlap
    model = FakeModel(respond=availability)
    harness = make_ws_harness(mcp_stub, model, tmp_path)
    alice, bob = sign(sub="1"), sign(sub="2")
    with (
        TestClient(harness.app) as client,
        connect(client) as ws_a,
        connect(client) as ws_b,
    ):
        auth(ws_a, alice)
        auth(ws_b, bob)
        chat(ws_a, "a1", "Tem vaga?")
        chat(ws_b, "b1", "Tem vaga?")
        reply_a = collect_reply(ws_a, "a1")
        reply_b = collect_reply(ws_b, "b1")
    by_cid = {c.correlation_id: c.meta_token for c in mcp_stub.calls}
    assert by_cid == {reply_a[0]["correlation_id"]: alice, reply_b[0]["correlation_id"]: bob}
