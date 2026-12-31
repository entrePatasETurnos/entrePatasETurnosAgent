"""A signed-in person chats over one live connection (spec 004 User Story 1)."""

from __future__ import annotations

import io
import threading
from pathlib import Path
from typing import cast

import anyio
from starlette.testclient import TestClient

from entrepataseturnos_agent.chat.service import ChatService
from entrepataseturnos_agent.tools.catalog import ToolCatalog
from entrepataseturnos_agent.tools.client import McpClient, build_http_client
from entrepataseturnos_agent.tools.registry import ENTREPATAS_MCP
from entrepataseturnos_agent.tools.toolbox import Toolbox
from entrepataseturnos_agent.web.app import AppDeps, ServingState, create_app
from entrepataseturnos_agent.web.auth import JwtVerifier
from entrepataseturnos_agent.web.schemas import Turn
from tests.contract.mcp_stub import StubMcp, serve
from tests.fakes import FakeCore, FakeLLM
from tests.support import ISSUER, rsa_key, sign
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


def test_reply_events_in_order(mcp_stub: StubMcp, tmp_path: Path, logs: io.StringIO) -> None:
    core = FakeCore(ANSWER, tool="stays_free_dates", arguments=FREE_DATES, delta_size=5)
    harness = make_ws_harness(mcp_stub, core, tmp_path)
    token = sign(sub="42")
    with TestClient(harness.app) as client, connect(client) as ws:
        auth(ws, token)
        chat(ws, "m1", "Quais datas estão livres em janeiro?")
        reply = collect_reply(ws, "m1")

    kinds = [e["type"] for e in reply]
    assert kinds[:2] == ["ack", "activity"] and kinds[-1] == "done"
    assert set(kinds[2:-1]) == {"delta"}
    assert answer_text(reply) == ANSWER
    assert reply[1] == {
        "type": "activity",
        "id": "m1",
        "kind": "availability",
        "label": "Consultando disponibilidade…",
    }
    cid = reply[0]["correlation_id"]
    assert reply[-1]["finish"] == "complete" and reply[-1]["correlation_id"] == cid
    # The tool ran as the person, under this message's correlation ID.
    assert [(c.name, c.meta_token, c.correlation_id) for c in mcp_stub.calls] == [
        ("stays_free_dates", token, cid)
    ]
    completed = events(logs, "chat.completed")
    assert len(completed) == 1 and completed[0]["tool_calls"] == 1


def test_ack_comes_before_the_answer(mcp_stub: StubMcp, tmp_path: Path) -> None:
    gate = threading.Event()

    async def wait_for_gate() -> str:
        while not gate.is_set():
            await anyio.sleep(0.01)
        return "oi"

    harness = make_ws_harness(mcp_stub, FakeCore(wait_for_gate), tmp_path)
    with TestClient(harness.app) as client, connect(client) as ws:
        auth(ws)
        chat(ws, "m1", "oi")
        assert recv(ws, timeout=1.0)["type"] == "ack"
        gate.set()
        assert collect_reply(ws, "m1")[-1]["type"] == "done"


def test_history_reaches_the_core(mcp_stub: StubMcp, tmp_path: Path) -> None:
    core = FakeCore()
    harness = make_ws_harness(mcp_stub, core, tmp_path)
    with TestClient(harness.app) as client, connect(client) as ws:
        auth(ws)
        chat(ws, "m1", "e em fevereiro?", [{"role": "user", "text": "janeiro?"}])
        collect_reply(ws, "m1")
    assert core.calls[0].message == "e em fevereiro?"
    assert core.calls[0].history == (Turn(role="user", text="janeiro?"),)


def test_two_people_at_once_each_use_their_own_token(mcp_stub: StubMcp, tmp_path: Path) -> None:
    mcp_stub.tool_delay = 0.2  # both tool calls overlap
    harness = make_ws_harness(mcp_stub, FakeCore(tool="profile_me"), tmp_path)
    alice, bob = sign(sub="1"), sign(sub="2")
    with (
        TestClient(harness.app) as client,
        connect(client) as ws_a,
        connect(client) as ws_b,
    ):
        auth(ws_a, alice)
        auth(ws_b, bob)
        chat(ws_a, "a1", "Meu perfil")
        chat(ws_b, "b1", "Meu perfil")
        reply_a = collect_reply(ws_a, "a1")
        reply_b = collect_reply(ws_b, "b1")
    by_cid = {c.correlation_id: c.meta_token for c in mcp_stub.calls}
    assert by_cid == {reply_a[0]["correlation_id"]: alice, reply_b[0]["correlation_id"]: bob}


# --- the real core, end to end but for the model -------------------------------------------------


def ask_the_real_core(url: str, tmp_path: Path) -> list[dict[str, object]]:
    (tmp_path / "t").write_text("svc")
    mcp = McpClient(url, ENTREPATAS_MCP, build_http_client(tmp_path / "t"))
    tools = Toolbox(mcp, ToolCatalog(mcp), timeout_seconds=5, result_max_bytes=32768)
    app = create_app(
        AppDeps(
            state=ServingState(),
            verifier=JwtVerifier(rsa_key().public_key(), ISSUER),
            chat=ChatService(tools, FakeLLM(), deadline_seconds=10),
        )
    )
    with TestClient(app) as client, connect(client) as ws:
        auth(ws)
        chat(ws, "m1", "oi")
        return collect_reply(ws, "m1")


def test_the_real_core_answers_about_the_persons_dog(tmp_path: Path) -> None:
    with serve(StubMcp()) as stub:
        reply = ask_the_real_core(stub.url, tmp_path)
    assert reply[-1]["type"] == "done"
    assert answer_text(reply) == "Cachorro selecionado: Rex."


def test_the_real_core_says_when_mcp_is_down(tmp_path: Path) -> None:
    last = ask_the_real_core("http://127.0.0.1:9/mcp", tmp_path)[-1]
    assert last["type"] == "error" and cast(dict[str, str], last["error"])["code"] == "unavailable"
