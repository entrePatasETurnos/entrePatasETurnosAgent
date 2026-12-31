"""A session remembers the chosen dog between messages, for its own person only."""

from __future__ import annotations

import json
from typing import cast

import pytest
from pydantic import SecretStr

from entrepataseturnos_agent.chat.port import ChatStats
from entrepataseturnos_agent.chat.service import ChatService
from entrepataseturnos_agent.tools.catalog import CatalogEntry
from entrepataseturnos_agent.tools.client import McpUnavailable
from entrepataseturnos_agent.tools.toolbox import ToolAnswer, Toolbox
from entrepataseturnos_agent.web.auth import CallerIdentity
from entrepataseturnos_agent.web.schemas import ChatRequest, Turn
from tests.fakes import FakeLLM
from tests.unit.test_dogs import CATALOG, MEL, THOR, Sink, pets

BOB = {"id": 9, "name": "Bob", "species": "DOG"}
THOR_CHOSEN = "Cachorro selecionado: Thor."
MEL_CHOSEN = "Cachorro selecionado: Mel."

pytestmark = pytest.mark.anyio


@pytest.fixture
def anyio_backend() -> str:
    return "asyncio"


class Tools:
    pets = pets(THOR, MEL)

    async def available(self) -> CatalogEntry:
        return CATALOG

    async def call(self, name: str, arguments: object, identity: CallerIdentity) -> ToolAnswer:
        return self.pets if name == "pets_list_all" else ToolAnswer('{"name":"SECRET-PROFILE"}')


class Chat:
    def __init__(self, max_sessions: int = 10) -> None:
        self.tools = Tools()
        self.service = ChatService(
            cast(Toolbox, self.tools), FakeLLM(), deadline_seconds=5, max_sessions=max_sessions
        )

    async def ask(
        self,
        message: str,
        session: str | None = "s1",
        subject: str = "1",
        history: tuple[Turn, ...] = (),
    ) -> str:
        me = CallerIdentity(subject, SecretStr("SECRET-TOKEN"), "p", 0.0)
        request = ChatRequest(message=message, history=history, session_id=session)
        sink = Sink()
        await self.service.answer(request, me, ChatStats(), sink=sink)
        return sink.text


async def test_remembers_without_history() -> None:
    chat = Chat()
    assert await chat.ask("o Thor") == THOR_CHOSEN
    assert await chat.ask("amanhã") == THOR_CHOSEN
    assert await chat.ask("melhor a Mel") == MEL_CHOSEN
    assert await chat.ask("amanhã") == MEL_CHOSEN


async def test_nobody_else_and_no_other_session_sees_it() -> None:
    chat = Chat()
    await chat.ask("o Thor")
    for session, subject in (("s1", "2"), ("s2", "1"), (None, "1")):
        assert (await chat.ask("amanhã", session, subject)).startswith("Para qual cachorro?")


async def test_a_number_answers_the_question() -> None:
    chat = Chat()
    question = await chat.ask("banho")
    assert await chat.ask("2", history=(Turn(role="assistant", text=question),)) == MEL_CHOSEN


async def test_the_session_wins_over_an_older_history() -> None:
    chat = Chat()
    await chat.ask("a Mel")
    old = (Turn(role="user", text="o Thor"), Turn(role="assistant", text=THOR_CHOSEN))
    assert await chat.ask("amanhã", history=old) == MEL_CHOSEN


async def test_a_removed_dog_is_forgotten() -> None:
    chat = Chat()
    await chat.ask("o Thor")
    chat.tools.pets = pets(MEL, BOB)
    assert (await chat.ask("amanhã")).startswith("Para qual cachorro?")


async def test_a_failed_message_does_not_break_the_session() -> None:
    chat = Chat()
    await chat.ask("o Thor")
    chat.tools.pets = ToolAnswer("falhou", is_error=True)
    with pytest.raises(McpUnavailable):
        await chat.ask("a Mel")
    chat.tools.pets = pets(THOR, MEL)
    assert await chat.ask("amanhã") == THOR_CHOSEN


async def test_the_least_recent_session_is_dropped_and_history_fills_in() -> None:
    chat = Chat(max_sessions=2)
    await chat.ask("o Thor", "s1")
    await chat.ask("o Thor", "s2")
    await chat.ask("amanhã", "s1")
    await chat.ask("o Thor", "s3")  # drops s2
    assert set(chat.service._saver.storage) == {"1:s1", "1:s3"}
    assert await chat.ask("amanhã", "s2", history=(Turn(role="user", text="Mel"),)) == MEL_CHOSEN


async def test_only_the_small_state_is_saved() -> None:
    chat = Chat()
    await chat.ask("o Thor", history=(Turn(role="user", text="SECRET-HISTORY"),))
    saver = chat.service._saver
    saved = await saver.aget({"configurable": {"thread_id": "1:s1"}})
    assert saved is not None
    assert saved["channel_values"]["dog"] == {
        "id": 1,
        "name": "Thor",
        "size": None,
        "coat": None,
    }
    everything = repr((saver.storage, saver.blobs, saver.writes)) + json.dumps(
        saved["channel_values"], default=repr
    )
    assert "SECRET" not in everything
